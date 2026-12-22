"""``POST /api/v2/publications/sync`` endpoint.

Kept for existing callers. It starts the same task as
``POST /api/v2/admin/sync/publications`` and only answers in its own shape.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.sync_service import start_publication_sync_task
from app.auth import require_admin
from app.database import get_db

from .schemas import SyncResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["publications"])


@router.post(
    "/sync",
    response_model=SyncResponse,
    summary="Sync publication data from PubMed and Europe PMC (admin only)",
    description="""
    Fetches missing citations, and missing or outdated abstracts and open-access
    full texts, for all PMIDs cited by phenopackets.

    **Requires:** Admin authentication

    The endpoint returns immediately and fetching continues in the background.
    Poll `/api/v2/admin/sync/publications/status` for its progress.
    """,
    dependencies=[Depends(require_admin)],
)
async def sync_publications(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Start the publication sync."""
    plan, task, already_running = await start_publication_sync_task(
        background_tasks, db, force=False
    )
    if task is None:
        status, message = "completed", "All publications already synced"
    elif already_running:
        status, message = "already_running", "A publication sync is already running"
    else:
        status = "sync_started"
        message = f"Background sync initiated for {task.total} publications"

    return SyncResponse(
        status=status,
        message=message,
        total_pmids=plan.cited,
        already_stored=plan.cited_with_citation,
        to_fetch=len(plan.pmids),
    )
