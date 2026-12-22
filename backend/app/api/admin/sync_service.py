"""Start and run the background syncs of the admin API.

Each ``run_*`` coroutine is enqueued by an endpoint via ``BackgroundTasks`` and
runs outside the request lifecycle, so it creates its own database session and
reports its state to the durable :class:`SyncTaskStore`.

No sync deletes stored data before it holds the replacement: ``force`` re-fetches
and upserts, and a failed fetch leaves the old row.
"""

from __future__ import annotations

import functools
import logging
from typing import Awaitable, Callable, Optional

from fastapi import BackgroundTasks
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.schemas import SyncTaskResponse
from app.api.admin.task_state import (
    SyncTaskState,
    SyncTaskStore,
    TaskKind,
    get_sync_task_store,
)
from app.core.config import settings
from app.database import async_session_maker
from app.phenopackets.routers.aggregations.sql_fragments import (
    get_pending_variants_query,
    get_unique_variants_query,
)
from app.publications.sync import (
    SyncCounts,
    SyncPlan,
    plan_publication_sync,
    run_publication_sync,
)
from app.reference.service import initialize_reference_data, sync_chr17q12_genes
from app.search.mv_refresh import schedule_refresh_if_stale
from app.variants.service import get_variant_annotations_batch

logger = logging.getLogger(__name__)


def already_running_response(active: SyncTaskState) -> SyncTaskResponse:
    """Answer a start request while a task of that kind is still active.

    Two syncs of one kind would fetch everything twice from the same upstream.
    """
    return SyncTaskResponse(
        task_id=active.task_id,
        status=active.status.value,
        message="A sync of this kind is already running",
        items_to_process=active.total,
        estimated_time_seconds=None,
    )


def _kept_alive(task: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """Renew the heartbeat of a background task for as long as it runs."""

    @functools.wraps(task)
    async def wrapper(task_id: str, store: SyncTaskStore, *args, **kwargs) -> None:
        async with store.heartbeat(task_id):
            await task(task_id, store, *args, **kwargs)

    return wrapper


async def _log_result(kind: str, task_id: str, store: SyncTaskStore) -> None:
    """Log the final counters of a finished task."""
    final = await store.get(task_id)
    if final is not None:
        logger.info(
            "%s finished: %s processed, %s errors", kind, final.processed, final.errors
        )


async def start_publication_sync_task(
    background_tasks: BackgroundTasks, db: AsyncSession, *, force: bool
) -> tuple[SyncPlan, Optional[SyncTaskState], bool]:
    """Plan a publication sync and enqueue it unless there is nothing to do.

    Args:
        background_tasks: The request's background tasks.
        db: The request session, used for planning only.
        force: Re-fetch every citation.

    Returns:
        The plan, the task that does the work (``None`` when nothing is due),
        and whether that task was already running before this request.
    """
    plan = await plan_publication_sync(db, force=force)
    store = get_sync_task_store()
    active = await store.get_active(TaskKind.PUBLICATION)
    if active is not None:
        return plan, active, True
    if not plan.pmids:
        return plan, None, False
    state = await store.create(TaskKind.PUBLICATION, total=len(plan.pmids))
    background_tasks.add_task(run_publication_sync_task, state.task_id, store, plan)
    return plan, state, False


@_kept_alive
async def run_publication_sync_task(
    task_id: str, store: SyncTaskStore, plan: SyncPlan
) -> None:
    """Background task: fetch the citations, abstracts and full texts of *plan*."""
    await store.mark_running(task_id)

    async def report(counts: SyncCounts) -> None:
        await store.update_counts(
            task_id, processed=counts.processed, errors=counts.errors
        )

    try:
        async with async_session_maker() as db:
            await run_publication_sync(
                db, plan, fetched_by="admin_sync", on_progress=report
            )
        # Publication titles are part of the global search index.
        await schedule_refresh_if_stale()
        await store.complete(task_id)
        await _log_result("Publication sync", task_id, store)
    except Exception as exc:  # noqa: BLE001 - never leave a task in "running"
        await store.fail(task_id, str(exc))
        logger.exception("Publication sync failed")


async def fetch_variants_to_sync(db: AsyncSession, *, force: bool) -> list[str]:
    """Return the variant ids that a variant sync has to annotate.

    Args:
        db: The async session.
        force: Return every variant instead of only those without annotation.

    Returns:
        The variant ids, sorted.
    """
    query = get_unique_variants_query() if force else get_pending_variants_query()
    result = await db.execute(text(query))
    return sorted(row.variant_id for row in result.fetchall())


@_kept_alive
async def run_variant_sync(
    task_id: str, store: SyncTaskStore, *, force: bool = False
) -> None:
    """Background task: sync VEP annotations for pending (or all) variants."""
    await store.mark_running(task_id)

    try:
        async with async_session_maker() as db:
            variant_ids = await fetch_variants_to_sync(db, force=force)
            processed = errors = 0
            await store.update_counts(
                task_id, processed=0, total=len(variant_ids), errors=0
            )

            batch_size = settings.external_apis.vep.batch_size
            for start in range(0, len(variant_ids), batch_size):
                batch = variant_ids[start : start + batch_size]
                try:
                    results = await get_variant_annotations_batch(
                        batch,
                        db,
                        fetched_by="admin_sync",
                        batch_size=batch_size,
                        force=force,
                    )
                except Exception:  # noqa: BLE001 - isolate per batch, continue sync
                    await db.rollback()
                    logger.exception("Variant batch failed")
                    results = {}
                annotated = sum(1 for vid in batch if results.get(vid))
                processed += annotated
                errors += len(batch) - annotated
                await store.update_counts(task_id, processed=processed, errors=errors)

        await schedule_refresh_if_stale()
        await store.complete(task_id)
        await _log_result("Variant sync", task_id, store)
    except Exception as exc:  # noqa: BLE001 - never leave a task in "running"
        await store.fail(task_id, str(exc))
        logger.exception("Variant sync failed")


@_kept_alive
async def run_reference_init(task_id: str, store: SyncTaskStore) -> None:
    """Background task: initialise reference data (GRCh38 + HNF1B core)."""
    await store.mark_running(task_id)

    try:
        async with async_session_maker() as db:
            result = await initialize_reference_data(db)
            await store.update_counts(
                task_id,
                processed=result.imported,
                total=result.total,
                errors=result.errors,
            )

        await schedule_refresh_if_stale()
        await store.complete(task_id)
        logger.info("Reference data init completed: %s items created", result.imported)

    except Exception as exc:  # noqa: BLE001
        # Best-effort: never leave a task stuck in "running" state.
        await store.fail(task_id, str(exc))
        logger.error("Reference data init failed: %s", exc)


@_kept_alive
async def run_genes_sync(task_id: str, store: SyncTaskStore) -> None:
    """Background task: sync chr17q12 genes from Ensembl REST."""
    await store.mark_running(task_id)

    try:
        async with async_session_maker() as db:
            result = await sync_chr17q12_genes(db)
            await store.update_counts(
                task_id,
                processed=result.imported + result.updated,
                total=result.total,
                errors=result.errors,
            )

        await schedule_refresh_if_stale()
        await store.complete(task_id)
        logger.info(
            "Gene sync completed: %s imported, %s updated, %s errors",
            result.imported,
            result.updated,
            result.errors,
        )

    except Exception as exc:  # noqa: BLE001
        # Best-effort: never leave a task stuck in "running" state.
        await store.fail(task_id, str(exc))
        logger.error("Gene sync failed: %s", exc)
