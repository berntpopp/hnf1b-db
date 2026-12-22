"""``GET /api/v2/publications/{pmid}/metadata`` endpoint."""

from __future__ import annotations

import json
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_optional_user
from app.auth.dependencies import is_curator_or_admin
from app.database import get_db
from app.middleware.rate_limiter import check_rate_limit
from app.models.user import User
from app.publications.service import (
    PLACEHOLDER_TITLES,
    PubMedError,
    PubMedNotFoundError,
    PubMedRateLimitError,
    PubMedTimeoutError,
    get_publication_metadata,
    get_stored_metadata,
    validate_pmid,
)

from .schemas import PublicationMetadataResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["publications"])

_CITED_BY_PUBLISHED_RECORD = text("""
    SELECT EXISTS (
        SELECT 1
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
        WHERE p.deleted_at IS NULL
          AND p.state = 'published'
          AND r.content_jsonb->'metaData'->'externalReferences'
              @> CAST(:reference AS jsonb)
    )
""")


async def _is_cited_by_published_record(pmid: str, db: AsyncSession) -> bool:
    """Return whether a published record cites *pmid*."""
    result = await db.execute(
        _CITED_BY_PUBLISHED_RECORD, {"reference": json.dumps([{"id": pmid}])}
    )
    return bool(result.scalar())


def _to_response(metadata: dict) -> dict:
    """Return *metadata* in the shape of :class:`PublicationMetadataResponse`."""
    return {**metadata, "fetched_at": metadata["fetched_at"].isoformat()}


@router.get(
    "/{pmid}/metadata",
    response_model=PublicationMetadataResponse,
    summary="Get publication metadata",
    description="""
    Returns the stored citation of a publication. A missing citation is fetched
    from PubMed once and then stored, if a published record cites the PMID or if
    a curator asks for it. For any other PMID the answer is 404.

    **PMID Format:**
    - Accepts: `PMID:12345678` or `12345678`
    - Returns: Normalized `PMID:12345678` format

    **Data Source:** PubMed E-Utilities API
    """,
    response_description="Publication metadata with authors, journal, year, DOI",
    responses={
        200: {
            "description": "Successfully retrieved metadata (stored or from PubMed)",
        },
        400: {
            "description": "Invalid PMID format",
            "content": {
                "application/json": {
                    "example": {"detail": "Invalid PMID format: abc123"}
                }
            },
        },
        404: {
            "description": "PMID not cited by this database or not in PubMed",
            "content": {
                "application/json": {
                    "example": {"detail": "PMID 99999999 not found in PubMed"}
                }
            },
        },
        429: {"description": "Too many requests from this client"},
        503: {"description": "PubMed is unavailable or rate limits this server"},
        504: {"description": "PubMed did not answer in time"},
    },
)
async def get_publication_metadata_endpoint(
    pmid: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Optional[User] = Depends(get_optional_user),
):
    """Get publication metadata by PMID."""
    try:
        pmid = validate_pmid(pmid)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid PMID format: {exc}",
        ) from exc

    # A stored row can belong to a draft, so it needs the same check as a miss.
    # Both give the same answer, or the difference would reveal the draft.
    visible = is_curator_or_admin(user) or await _is_cited_by_published_record(pmid, db)
    stored = await get_stored_metadata(pmid, db) if visible else None
    if stored is not None and stored["title"] not in PLACEHOLDER_TITLES:
        return _to_response(stored)

    # Everything below can call PubMed and add a row.
    await check_rate_limit(request)
    if not visible:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Publication {pmid} is not part of this database",
        )

    try:
        return _to_response(await get_publication_metadata(pmid, db, fetched_by="api"))
    except PubMedNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PubMedError as exc:
        logger.warning("PubMed fetch failed for %s: %s", pmid, exc)
        if stored is not None:
            # The placeholder row still carries abstract and coverage.
            return _to_response(stored)
        if isinstance(exc, PubMedTimeoutError):
            raise HTTPException(
                status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
            ) from exc
        retry_after = "60" if isinstance(exc, PubMedRateLimitError) else "30"
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            headers={"Retry-After": retry_after},
        ) from exc
