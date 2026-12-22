"""Admin sync endpoints for publication metadata.

Owns ``POST /admin/sync/publications`` (start a sync task) and
``GET /admin/sync/publications/status`` (poll its progress).
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import queries
from app.api.admin._common import (
    idle_progress_response,
    progress_response_from_state,
)
from app.api.admin.schemas import SyncProgressResponse, SyncTaskResponse
from app.api.admin.sync_service import (
    already_running_response,
    start_publication_sync_task,
)
from app.api.admin.task_state import TaskKind, get_sync_task_store
from app.auth import get_current_user
from app.database import get_db
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


@router.post(
    "/sync/publications",
    response_model=SyncTaskResponse,
    summary="Start publication metadata sync",
    description="""
    Starts a background task that fetches publication data for all PMIDs cited
    by phenopackets.

    **Process:**
    1. Finds cited PMIDs without a citation, and those whose abstract and full
       text were never fetched completely or are out of date
    2. Fetches them from PubMed, PubTator3 and Europe PMC within their rate limits
    3. Stores the results. When a service gives no answer, stored data stays.

    **Parameters:**
    - force: Also re-fetch the citations that are already stored

    If a publication sync is already running, that task is returned.

    **Requires:** Admin authentication
    """,
)
async def start_publication_sync(
    background_tasks: BackgroundTasks,
    force: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start publication metadata sync task."""
    plan, task, already_running = await start_publication_sync_task(
        background_tasks, db, force=force
    )
    if task is None:
        return SyncTaskResponse(
            task_id="none",
            status="completed",
            message="All publications already synced",
            items_to_process=0,
            estimated_time_seconds=0,
        )
    if already_running:
        return already_running_response(task)

    logger.info(
        "Publication sync initiated by %s",
        current_user.username,
        extra={"task_id": task.task_id, "items": task.total},
    )
    return SyncTaskResponse(
        task_id=task.task_id,
        status="pending",
        message=f"Sync task queued for {task.total} publications",
        items_to_process=task.total,
        # Europe PMC allows one request per second, a citation takes less.
        estimated_time_seconds=len(plan.citations) // 2 + 2 * len(plan.fulltexts),
    )


@router.get(
    "/sync/publications/status",
    response_model=SyncProgressResponse,
    summary="Get publication sync progress",
    description="Returns the current status of the publication sync task.",
)
async def get_publication_sync_status(
    task_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Get publication sync task status."""
    store = get_sync_task_store()

    if task_id is None:
        latest = await store.get_latest(TaskKind.PUBLICATION)
        if latest is None:
            total, synced = await queries.fetch_publication_sync_stats(db)
            return idle_progress_response(synced=synced, total=total)
        return progress_response_from_state(latest)

    state = await store.get(task_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task {task_id} not found",
        )
    return progress_response_from_state(state)
