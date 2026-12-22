"""State-machine endpoints for phenopackets (Wave 7 D.1 §7.1).

Endpoints:
  POST /{phenopacket_id}/transitions
      Perform a state transition.  Delegates to
      ``PhenopacketStateService.transition``.  Requires curator or admin.

  POST /{phenopacket_id}/discard-draft
      Abandon the open draft of a published record.  Draft owner or admin.

  GET  /{phenopacket_id}/revisions
      List immutable revision rows for a phenopacket.  Curator/admin only;
      non-curator callers receive 404 (spec §7.2: "state is not exposed to
      non-curators").

  GET  /{phenopacket_id}/revisions/{revision_id}
      Single revision row with ``content_jsonb`` populated.
      Curator/admin only (404 for others).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.auth.dependencies import get_current_user, is_curator_or_admin, require_curator
from app.core.api_models import ApiErrorEnvelope
from app.database import get_db
from app.models.user import User
from app.phenopackets.models import (
    DiscardDraftRequest,
    Phenopacket,
    PhenopacketRevision,
    RevisionResponse,
    TransitionRequest,
)
from app.phenopackets.query_builders import build_phenopacket_response
from app.phenopackets.repositories import PhenopacketRepository
from app.phenopackets.routers.crud_helpers import MAX_PAGE_NUMBER
from app.phenopackets.routers.state_errors import (
    STATE_SERVICE_ERRORS,
    state_http_exception,
)
from app.phenopackets.services.state_service import PhenopacketStateService

router = APIRouter(tags=["phenopackets-state"])
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_revision_response(
    rev: PhenopacketRevision,
    pp: Phenopacket,
    *,
    include_content: bool = False,
) -> RevisionResponse:
    """Convert a PhenopacketRevision ORM row to the API schema."""
    actor_username: Optional[str] = None
    if rev.actor is not None:
        actor_username = rev.actor.username

    return RevisionResponse(
        id=rev.id,
        record_id=str(rev.record_id),
        phenopacket_id=pp.phenopacket_id,
        revision_number=rev.revision_number,
        state=rev.state,
        from_state=rev.from_state,
        to_state=rev.to_state,
        is_head_published=pp.head_published_revision_id == rev.id,
        change_reason=rev.change_reason,
        actor_id=rev.actor_id,
        actor_username=actor_username,
        actor_role=rev.actor_role,
        actor_role_at_decision_recorded=rev.actor_role is not None,
        decision_metadata=rev.decision_metadata,
        content_sha256=rev.content_sha256,
        ledger_version=rev.ledger_version,
        change_patch=rev.change_patch,
        created_at=rev.created_at,
        content_jsonb=rev.content_jsonb if include_content else None,
    )


async def _get_phenopacket_or_404(
    db: AsyncSession,
    phenopacket_id: str,
    *,
    include_deleted: bool = False,
) -> Phenopacket:
    """Fetch the phenopacket row in any workflow state, or raise 404."""
    repo = PhenopacketRepository(db)
    pp = await repo.get_by_id(phenopacket_id, include_deleted=include_deleted)
    if pp is None:
        raise HTTPException(status_code=404, detail="Phenopacket not found")
    return pp


async def _transition_response(
    db: AsyncSession, pp: Phenopacket, rev: PhenopacketRevision
) -> Dict[str, Any]:
    """Render a committed transition as ``{"phenopacket": …, "revision": …}``."""
    # Re-fetch to get eager-loaded actor relationships for the response builder
    pp_reloaded = await PhenopacketRepository(db).get_by_id(pp.phenopacket_id) or pp

    # Builder now populates all state fields including effective_state (spec §4.2.4–6).
    pp_response = build_phenopacket_response(pp_reloaded, include_state=True)
    pp_dict = pp_response.model_dump()

    # Reload the revision with actor eager-loaded
    rev_reloaded = (
        await db.execute(
            select(PhenopacketRevision)
            .where(PhenopacketRevision.id == rev.id)
            .options(selectinload(PhenopacketRevision.actor))
        )
    ).scalar_one()

    rev_response = _build_revision_response(
        rev_reloaded, pp_reloaded, include_content=True
    )

    return {
        "phenopacket": pp_dict,
        "revision": rev_response.model_dump(),
    }


# ---------------------------------------------------------------------------
# POST /{phenopacket_id}/transitions
# ---------------------------------------------------------------------------


@router.post(
    "/{phenopacket_id}/transitions",
    response_model=Dict[str, Any],
    responses={
        status: {"model": ApiErrorEnvelope} for status in (401, 403, 404, 409, 422, 500)
    },
    summary="Perform a state transition",
)
async def post_transition(
    phenopacket_id: str,
    body: TransitionRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_curator),
) -> Dict[str, Any]:
    """Perform a state-machine transition on a phenopacket.

    Delegates to ``PhenopacketStateService.transition``.

    Returns ``{"phenopacket": PhenopacketResponse, "revision": RevisionResponse}``.

    ``routers/state_errors.py`` maps service failures to HTTP errors.
    """
    pp = await _get_phenopacket_or_404(db, phenopacket_id)

    svc = PhenopacketStateService(db, background_tasks=background_tasks)
    try:
        pp, rev = await svc.transition(
            pp.id,
            to_state=body.to_state,
            reason=body.reason,
            expected_revision=body.revision,
            actor=current_user,
            candidate_revision_id=body.candidate_revision_id,
            candidate_content_sha256=body.candidate_content_sha256,
            approved_revision_id=body.approved_revision_id,
            approved_content_sha256=body.approved_content_sha256,
            attestation=body.attestation,
        )
        await db.commit()
    except STATE_SERVICE_ERRORS as exc:
        await db.rollback()
        raise state_http_exception(exc) from exc
    except RuntimeError as exc:
        await db.rollback()
        logger.exception("Unexpected error during transition of %s", phenopacket_id)
        raise HTTPException(status_code=500, detail="Transition failed") from exc

    return await _transition_response(db, pp, rev)


@router.post(
    "/{phenopacket_id}/discard-draft",
    response_model=Dict[str, Any],
    responses={
        status: {"model": ApiErrorEnvelope} for status in (401, 403, 404, 409, 422)
    },
    summary="Discard the open draft of a published phenopacket",
)
async def post_discard_draft(
    phenopacket_id: str,
    body: DiscardDraftRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_curator),
) -> Dict[str, Any]:
    """Abandon a published record's open draft (draft owner or admin).

    Public content does not change, and the discarded revisions stay in the
    history. Only a ``draft`` or ``changes_requested`` draft qualifies: withdraw
    a candidate, or reopen an approved one, before discarding it. A record that
    was never published returns 409 as well; delete or archive that instead.

    Returns the same body as ``POST /{phenopacket_id}/transitions``.
    """
    pp = await _get_phenopacket_or_404(db, phenopacket_id)
    try:
        pp, rev = await PhenopacketStateService(db).discard_draft(
            pp.id,
            reason=body.reason,
            expected_revision=body.revision,
            actor=current_user,
        )
        await db.commit()
    except STATE_SERVICE_ERRORS as exc:
        await db.rollback()
        raise state_http_exception(exc) from exc
    return await _transition_response(db, pp, rev)


# ---------------------------------------------------------------------------
# GET /{phenopacket_id}/revisions  (list)
# ---------------------------------------------------------------------------


@router.get(
    "/{phenopacket_id}/revisions",
    response_model=Dict[str, Any],
    summary="List revisions for a phenopacket (curator/admin only)",
)
async def list_revisions(
    phenopacket_id: str,
    page_size: int = Query(50, alias="page[size]", ge=1, le=500),
    page_number: int = Query(1, alias="page[number]", ge=1, le=MAX_PAGE_NUMBER),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """List revision rows for a phenopacket.

    Curator and admin only — non-curator callers receive 404 (spec §7.2).
    The list response omits ``content_jsonb`` to keep payload size small.
    Use the detail endpoint to fetch a specific revision's content.

    Ordered by ``created_at DESC`` (newest first).
    """
    if not is_curator_or_admin(current_user):
        raise HTTPException(status_code=404, detail="Phenopacket not found")

    # Deleted records keep their history; a restore needs their revision.
    pp = await _get_phenopacket_or_404(db, phenopacket_id, include_deleted=True)

    # Count
    count_result = await db.execute(
        select(func.count())
        .select_from(PhenopacketRevision)
        .where(PhenopacketRevision.record_id == pp.id)
    )
    total = int(count_result.scalar() or 0)

    # Paginated list
    offset = (page_number - 1) * page_size
    rows_result = await db.execute(
        select(PhenopacketRevision)
        .where(PhenopacketRevision.record_id == pp.id)
        .options(
            selectinload(PhenopacketRevision.actor),
            defer(PhenopacketRevision.content_jsonb),
        )
        .order_by(
            PhenopacketRevision.created_at.desc(),
            PhenopacketRevision.revision_number.desc(),
        )
        .offset(offset)
        .limit(page_size)
    )
    rows = rows_result.scalars().all()

    data = [
        _build_revision_response(rev, pp, include_content=False).model_dump()
        for rev in rows
    ]

    return {
        "data": data,
        "meta": {
            "total": total,
            "page": page_number,
            "page_size": page_size,
        },
    }


# ---------------------------------------------------------------------------
# GET /{phenopacket_id}/revisions/{revision_id}  (detail)
# ---------------------------------------------------------------------------


@router.get(
    "/{phenopacket_id}/revisions/{revision_id}",
    response_model=Dict[str, Any],
    summary="Get a single revision with full content (curator/admin only)",
)
async def get_revision(
    phenopacket_id: str,
    revision_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Return a single revision row with ``content_jsonb`` populated.

    Curator and admin only — non-curator callers receive 404.
    """
    if not is_curator_or_admin(current_user):
        raise HTTPException(status_code=404, detail="Phenopacket not found")

    # Deleted records keep their history; a restore needs their revision.
    pp = await _get_phenopacket_or_404(db, phenopacket_id, include_deleted=True)

    rev_result = await db.execute(
        select(PhenopacketRevision)
        .where(
            PhenopacketRevision.id == revision_id,
            PhenopacketRevision.record_id == pp.id,
        )
        .options(selectinload(PhenopacketRevision.actor))
    )
    rev = rev_result.scalar_one_or_none()
    if rev is None:
        raise HTTPException(status_code=404, detail="Revision not found")

    return _build_revision_response(rev, pp, include_content=True).model_dump()
