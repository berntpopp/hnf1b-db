"""Phenopacket "related lookup" endpoints.

Owns three read-only endpoints that fan out from a phenopacket id or
an external reference:

- ``GET /{phenopacket_id}/audit`` — audit trail for one phenopacket
- ``GET /by-variant/{variant_id}`` — phenopackets referencing a variant
- ``GET /by-publication/{pmid}`` — phenopackets citing a publication

Extracted during Wave 4 from the monolithic ``crud.py``. The router
still mounts at the same ``/phenopackets`` prefix (via
``routers/__init__.py``), so the HTTP paths are unchanged.
"""

from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.auth import require_curator
from app.database import get_db
from app.phenopackets.models import PhenopacketAuditResponse, PhenopacketRevision
from app.phenopackets.privacy import redact_public_document
from app.phenopackets.repositories import PhenopacketRepository
from app.phenopackets.routers.crud_helpers import MAX_OFFSET, validate_pmid

logger = logging.getLogger(__name__)

router = APIRouter(tags=["phenopackets-crud"])


@router.get("/{phenopacket_id}/audit", response_model=List[PhenopacketAuditResponse])
async def get_phenopacket_audit_history(
    phenopacket_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_curator),
):
    """Get the merged audit history for a phenopacket.

    Returns entries from two sources, merged and sorted by timestamp
    (most recent first):

    - ``source='audit'`` — rows from ``phenopacket_audit`` (CREATE events
      and any legacy pre-Wave-7 UPDATE/DELETE entries).
    - ``source='revision'`` — rows from ``phenopacket_revisions`` (Wave 7
      D.1 state-machine transitions and draft inplace-saves).

    Works even for soft-deleted phenopackets so the full history is
    always accessible.
    """
    repo = PhenopacketRepository(db)

    # Verify phenopacket exists (include soft-deleted for history view)
    phenopacket = await repo.get_by_id(phenopacket_id, include_deleted=True)
    if phenopacket is None:
        raise HTTPException(status_code=404, detail="Phenopacket not found")

    # ------------------------------------------------------------------
    # Source 1: phenopacket_audit rows (pre-D.1 + CREATE events)
    # ------------------------------------------------------------------
    audit_entries = await repo.list_audit_history(phenopacket_id)
    result: list[PhenopacketAuditResponse] = [
        PhenopacketAuditResponse(
            id=str(audit.id),
            phenopacket_id=audit.phenopacket_id,
            action=audit.action,
            changed_by=(
                audit.changed_by_user.username
                if audit.changed_by_user is not None
                else None
            ),
            changed_at=audit.changed_at,
            change_reason=audit.change_reason,
            change_summary=audit.change_summary,
            change_patch=audit.change_patch,
            old_value=audit.old_value,
            new_value=audit.new_value,
            source="audit",
            state_transition=None,
        )
        for audit in audit_entries
    ]

    # ------------------------------------------------------------------
    # Source 2: phenopacket_revisions rows (Wave 7 D.1 state machine)
    # ------------------------------------------------------------------
    rev_stmt = (
        select(PhenopacketRevision)
        # Not joined to phenopackets: the global soft-delete filter would then
        # hide the history of a deleted record.
        .where(PhenopacketRevision.record_id == phenopacket.id)
        .options(
            selectinload(PhenopacketRevision.actor),
            defer(PhenopacketRevision.content_jsonb),
        )
        .order_by(PhenopacketRevision.created_at.desc())
    )
    rev_rows = list((await db.execute(rev_stmt)).scalars().all())

    for rev in rev_rows:
        actor_username = rev.actor.username if rev.actor is not None else None
        result.append(
            PhenopacketAuditResponse(
                id=str(rev.id),
                phenopacket_id=phenopacket_id,
                action=rev.to_state,
                changed_by=actor_username,
                changed_at=rev.created_at,
                change_reason=rev.change_reason,
                change_summary=None,
                change_patch=rev.change_patch,
                old_value=None,
                new_value=None,
                source="revision",
                state_transition={"from": rev.from_state, "to": rev.to_state},
            )
        )

    # ------------------------------------------------------------------
    # Merge: sort combined list newest-first
    # ------------------------------------------------------------------
    result.sort(key=lambda e: e.changed_at, reverse=True)
    return result


@router.get("/by-variant/{variant_id}")
async def get_phenopackets_by_variant(
    variant_id: str,
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    db: AsyncSession = Depends(get_db),
):
    """Return every phenopacket that contains a specific variant id.

    Uses a parameterised JSONB query so the ``variant_id`` cannot be
    used for SQL injection. Returns a list of plain dicts with the
    raw phenopacket payload — the router does not go through the
    ``PhenopacketResponse`` Pydantic model here because several
    callers only need the embedded phenopacket JSON.
    """
    # Public endpoint — apply public visibility filter (I3 + I7).
    #
    # Visibility fix (Wave A): source content from the head-published revision
    # (``r.content_jsonb``), never the working copy ``p.phenopacket`` which may
    # hold an unpublished clone-to-draft edit. Both the EXISTS match predicate
    # and the returned payload use the head revision content. ``updated_at`` is
    # the publication time (see ``published_origin_id``): the record's own
    # timestamp also moves when a curator saves an unpublished draft.
    # Synthetic ``e2e-`` records are left out, as in the variant listing.
    query = text(
        """
    SELECT p.id, p.phenopacket_id, p.version, r.content_jsonb AS phenopacket,
           p.created_at, origin.created_at AS updated_at, p.schema_version
    FROM phenopackets p
    JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
    JOIN phenopacket_revisions origin ON origin.id = CASE
        WHEN r.event_type = 'draft_discarded'
        THEN CAST(r.decision_metadata->>'published_revision_id' AS BIGINT)
        ELSE r.id
    END
    WHERE p.deleted_at IS NULL
      AND p.state = 'published'
      AND p.head_published_revision_id IS NOT NULL
      AND p.phenopacket_id NOT LIKE 'e2e-%'
      AND EXISTS (
        SELECT 1
        FROM jsonb_array_elements(r.content_jsonb->'interpretations') as interp,
             jsonb_array_elements(
                 interp->'diagnosis'->'genomicInterpretations'
             ) as gi
        WHERE gi->'variantInterpretation'->'variationDescriptor'->>'id'
              = :variant_id
    )
    ORDER BY p.created_at DESC, p.id DESC
    LIMIT :limit OFFSET :offset
    """
    )

    result = await db.execute(
        query, {"variant_id": variant_id, "limit": limit, "offset": offset}
    )
    rows = result.mappings().all()

    # Return structured response with metadata and phenopacket data.
    # Note: phenopacket['id'] is the internal ID, not database record ID.
    return [
        {
            "phenopacket_id": row["phenopacket_id"],
            "version": row["version"],
            "phenopacket": redact_public_document(row["phenopacket"]),
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
            "schema_version": row["schema_version"],
        }
        for row in rows
    ]


@router.get("/by-publication/{pmid}", response_model=Dict)
async def get_by_publication(
    pmid: str,
    skip: int = Query(0, ge=0, le=MAX_OFFSET, description="Pagination offset"),
    limit: int = Query(100, ge=1, le=500, description="Max records (max: 500)"),
    sex: Optional[str] = Query(
        None,
        pattern="^(MALE|FEMALE|OTHER_SEX|UNKNOWN_SEX)$",
        description="Filter by sex",
    ),
    has_variants: Optional[bool] = Query(
        None, description="Filter by variant presence"
    ),
    db: AsyncSession = Depends(get_db),
):
    """Get phenopackets citing a specific publication.

    **Security:** PMID is validated to prevent SQL injection.

    **Parameters:**
    - **pmid**: PubMed ID (format: PMID:12345678 or just 12345678)
    - **skip**: Pagination offset (default: 0)
    - **limit**: Max records to return (default: 100, max: 500)
    - **sex**: Filter by sex (MALE|FEMALE|OTHER_SEX|UNKNOWN_SEX)
    - **has_variants**: Filter by variant presence (true/false)

    **Returns:**
    - Phenopackets where metaData.externalReferences contains this PMID
    - Total count of matching phenopackets
    - Pagination metadata

    **Error Codes:**
    - 400: Invalid PMID format or parameters
    - 404: No phenopackets found for this publication
    - 500: Database error
    """
    try:
        pmid = validate_pmid(pmid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # SECURITY: Cap limit to prevent excessive data exposure
    limit = min(limit, 500)

    # Public endpoint — apply public visibility filter (I3 + I7).
    #
    # Visibility fix (Wave A): source content from the head-published revision
    # (``r.content_jsonb``), never the working copy ``p.phenopacket``. Both the
    # PMID match predicate and the returned payload read the head content. A head
    # is always ``published``; saying so lets PostgreSQL use the partial indexes.
    query = """
        SELECT
            p.phenopacket_id,
            r.content_jsonb AS phenopacket
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
        WHERE r.content_jsonb->'metaData'->'externalReferences' @> :pmid_filter
        AND r.state = 'published'
        AND p.deleted_at IS NULL
        AND p.state = 'published'
        AND p.head_published_revision_id IS NOT NULL
        AND p.phenopacket_id NOT LIKE 'e2e-%'
    """

    pmid_filter = json.dumps([{"id": pmid}])

    params = {"pmid_filter": pmid_filter, "skip": skip, "limit": limit}

    if sex:
        query += " AND r.content_jsonb->'subject'->>'sex' = :sex"
        params["sex"] = sex

    if has_variants is not None:
        if has_variants:
            query += " AND jsonb_array_length(r.content_jsonb->'interpretations') > 0"
        else:
            query += (
                " AND (r.content_jsonb->'interpretations' IS NULL OR "
                "jsonb_array_length(r.content_jsonb->'interpretations') = 0)"
            )

    count_query = """
        SELECT COUNT(*)
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
        WHERE r.content_jsonb->'metaData'->'externalReferences' @> :pmid_filter
        AND r.state = 'published'
        AND p.deleted_at IS NULL
        AND p.state = 'published'
        AND p.head_published_revision_id IS NOT NULL
        AND p.phenopacket_id NOT LIKE 'e2e-%'
    """

    if sex:
        count_query += " AND r.content_jsonb->'subject'->>'sex' = :sex"
    if has_variants is not None:
        if has_variants:
            count_query += (
                " AND jsonb_array_length(r.content_jsonb->'interpretations') > 0"
            )
        else:
            count_query += (
                " AND (r.content_jsonb->'interpretations' IS NULL OR "
                "jsonb_array_length(r.content_jsonb->'interpretations') = 0)"
            )

    try:
        total_result = await db.execute(text(count_query), params)
        total = total_result.scalar()

        if total == 0:
            raise HTTPException(
                status_code=404,
                detail=f"No phenopackets found citing publication {pmid}",
            )

        query += " ORDER BY p.phenopacket_id LIMIT :limit OFFSET :skip"

        result = await db.execute(text(query), params)
        rows = result.fetchall()

        return {
            "data": [
                {
                    "phenopacket_id": row.phenopacket_id,
                    "phenopacket": redact_public_document(row.phenopacket),
                }
                for row in rows
            ],
            "total": total,
            "skip": skip,
            "limit": limit,
        }

    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        logger.error("Error fetching phenopackets for PMID %s: %s", pmid, exc)
        raise HTTPException(status_code=500, detail="Internal server error") from exc
