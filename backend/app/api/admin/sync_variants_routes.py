"""Admin sync endpoints for VEP variant annotations.

Owns ``POST /admin/sync/variants`` (start the sync task) and
``GET /admin/sync/variants/status`` (poll its progress).
"""
# ruff: noqa: E501 - SQL queries are more readable when not line-wrapped

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin._common import (
    idle_progress_response,
    progress_response_from_state,
)
from app.api.admin.schemas import SyncProgressResponse, SyncTaskResponse
from app.api.admin.sync_service import (
    already_running_response,
    fetch_variants_to_sync,
    run_variant_sync,
)
from app.api.admin.task_state import TaskKind, get_sync_task_store
from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.phenopackets.routers.aggregations.sql_fragments import (
    get_variant_sync_status_query,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


@router.post(
    "/sync/variants",
    response_model=SyncTaskResponse,
    summary="Start variant annotation sync",
    description="""
    Initiates a background task to sync variant annotations from Ensembl VEP.

    **Process:**
    1. Identifies unique variants in phenopackets without cached annotations (or all if force=true)
    2. Fetches annotations from VEP API (batches of 200, respecting rate limits)
    3. Stores permanently in database

    **Parameters:**
    - force: If true, re-fetch all variant annotations even if already cached.
      A stored annotation stays until its replacement has arrived.

    If a variant sync is already running, that task is returned.

    **Key optimization:** Only syncs unique variants, not per-phenopacket.

    **Requires:** Admin authentication
    """,
)
async def start_variant_sync(
    background_tasks: BackgroundTasks,
    force: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start variant annotation sync task."""
    store = get_sync_task_store()
    active = await store.get_active(TaskKind.VARIANT)
    if active is not None:
        return already_running_response(active)

    pending_count = len(await fetch_variants_to_sync(db, force=force))
    if pending_count == 0:
        return SyncTaskResponse(
            task_id="none",
            status="completed",
            message="All variants already annotated",
            items_to_process=0,
            estimated_time_seconds=0,
        )

    state = await store.create(TaskKind.VARIANT, total=pending_count)

    background_tasks.add_task(run_variant_sync, state.task_id, store, force=force)

    # Estimate time (batch of 50 takes ~3-4s + overhead)
    estimated_seconds = int((pending_count / 50 + 1) * 4)

    logger.info(
        "Variant sync initiated by %s",
        current_user.username,
        extra={"task_id": state.task_id, "items": pending_count},
    )

    return SyncTaskResponse(
        task_id=state.task_id,
        status="pending",
        message=f"Sync task queued for {pending_count} variants",
        items_to_process=pending_count,
        estimated_time_seconds=estimated_seconds,
    )


@router.get(
    "/sync/variants/status",
    response_model=SyncProgressResponse,
    summary="Get variant sync progress",
    description="Returns the current status of the variant annotation sync task.",
)
async def get_variant_sync_status(
    task_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Get variant annotation sync task status."""
    store = get_sync_task_store()

    if task_id is None:
        latest = await store.get_latest(TaskKind.VARIANT)
        if latest is None:
            query = text(get_variant_sync_status_query())
            result = await db.execute(query)
            stats = result.fetchone()
            if stats is None:
                raise HTTPException(
                    status_code=500, detail="Failed to fetch sync statistics"
                )
            return idle_progress_response(
                synced=stats.synced or 0, total=stats.total or 0
            )
        return progress_response_from_state(latest)

    state = await store.get(task_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task {task_id} not found",
        )
    return progress_response_from_state(state)
