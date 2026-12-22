"""Materialized view refresh utilities.

Provides functions for refreshing the global_search_index MV
and scheduling refreshes based on staleness.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

import app.database as app_database

logger = logging.getLogger(__name__)

_AGGREGATIONS = "SELECT refresh_all_aggregation_views()"

# In-memory timestamp of last refresh (per-process) and pending trailing refresh task
_last_refresh_time: datetime | None = None
_pending_refresh_task: asyncio.Task[None] | None = None


async def _delayed_refresh(delay_seconds: float) -> None:
    """Wait for the cooldown window to expire, then execute a trailing MV refresh."""
    global _pending_refresh_task
    try:
        await asyncio.sleep(max(0.01, delay_seconds))
        await refresh_global_search_index()
    except asyncio.CancelledError:
        return
    finally:
        _pending_refresh_task = None


def _ensure_trailing_refresh(delay_seconds: float) -> None:
    """Schedule a single trailing refresh task if one is not already active."""
    global _pending_refresh_task
    if _pending_refresh_task is not None and not _pending_refresh_task.done():
        return
    try:
        loop = asyncio.get_running_loop()
        _pending_refresh_task = loop.create_task(_delayed_refresh(delay_seconds))
    except RuntimeError:
        pass


async def refresh_global_search_index(
    db: AsyncSession | None = None,
    concurrently: bool = True,
) -> bool:
    """Refresh the global search and aggregation materialized views.

    A failure is logged as an error and reported in the return value, not
    raised: it must not undo the change that triggered the refresh. The two
    parts are independent, so one failing leaves the other refreshed.

    Args:
        db: Database session (if None, creates one via async_session_maker)
        concurrently: If True, refreshes the search index CONCURRENTLY
                     (doesn't block reads but requires unique index on MV)

    Returns:
        True if every view was refreshed.
    """
    global _last_refresh_time, _pending_refresh_task

    if _pending_refresh_task is not None and not _pending_refresh_task.done():
        current = asyncio.current_task()
        if _pending_refresh_task is not current:
            _pending_refresh_task.cancel()
            _pending_refresh_task = None

    if db is None:
        async with app_database.async_session_maker() as session:
            return await refresh_global_search_index(session, concurrently=concurrently)

    keyword = "CONCURRENTLY" if concurrently else ""
    started_at = datetime.now(timezone.utc)
    refreshed = True
    for name, statement in (
        (
            "global_search_index",
            f"REFRESH MATERIALIZED VIEW {keyword} global_search_index",
        ),
        ("aggregation views", _AGGREGATIONS),
    ):
        try:
            await db.execute(text(statement))
            await db.commit()
        except (SQLAlchemyError, asyncio.TimeoutError):
            await db.rollback()
            refreshed = False
            logger.exception(
                "Failed to refresh %s; public results stay outdated until a "
                "later refresh succeeds",
                name,
            )
    if refreshed:
        _last_refresh_time = started_at
        logger.info("Refreshed global_search_index and aggregation materialized views")
    return refreshed


async def schedule_refresh_if_stale(
    db: AsyncSession | None = None,
    max_age_seconds: int = 60,
) -> bool:
    """Refresh the views, or schedule a trailing refresh within the cooldown.

    The cooldown counts from this process's last refresh. A process that has
    not refreshed yet, such as an import or sync script, always does so at
    once: it may not live long enough to run a trailing refresh.

    Args:
        db: Database session (if None, creates one via async_session_maker)
        max_age_seconds: Minimum seconds between two refreshes

    Returns:
        True if immediate refresh was performed, False if throttled
        (with trailing refresh scheduled)
    """
    if db is None:
        async with app_database.async_session_maker() as session:
            return await schedule_refresh_if_stale(
                session, max_age_seconds=max_age_seconds
            )

    if _last_refresh_time:
        age = (datetime.now(timezone.utc) - _last_refresh_time).total_seconds()
        if age < max_age_seconds:
            _ensure_trailing_refresh(max_age_seconds - age)
            return False

    await refresh_global_search_index(db)
    return True
