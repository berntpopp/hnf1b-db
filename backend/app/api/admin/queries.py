# noqa: visibility: admin endpoint, intentionally exposes all states (curator_filter not appropriate; admins see all data including drafts and archived)
"""Raw SQL helper queries used by the admin endpoints.

Extracted from the old flat ``app/api/admin_endpoints.py`` during the
Wave 4 decomposition. Each function here returns a plain dict of the
columns the caller needs, so the ``endpoints`` module stays focused on
HTTP plumbing and does not need to touch SQL directly.

The SQL fragments that are shared with other modules (notably the
variant sync status queries used by both admin and the aggregations
sub-package) still live in
``app.phenopackets.routers.aggregations.sql_fragments`` — this module
only owns the queries that are admin-specific.
"""
# ruff: noqa: E501 - SQL queries are more readable when not line-wrapped

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.phenopackets.routers.aggregations.sql_fragments import (
    get_variant_sync_status_query,
)
from app.publications.sync import plan_publication_sync

logger = logging.getLogger(__name__)


# =============================================================================
# System-status / /status endpoint helpers
# =============================================================================


async def fetch_database_stats(db: AsyncSession) -> dict[str, int]:
    """Return aggregate DB counts used by ``/admin/status``."""
    stats_query = text(
        """
        SELECT
            (SELECT COUNT(*) FROM phenopackets WHERE deleted_at IS NULL) as phenopackets_count,
            (SELECT COUNT(*) FROM users WHERE is_active = true) as users_count,
            (SELECT COUNT(*) FROM publication_metadata) as publications_cached
        """
    )
    result = await db.execute(stats_query)
    row = result.fetchone()
    if row is None:
        raise HTTPException(
            status_code=500, detail="Failed to fetch database statistics"
        )
    return {
        "phenopackets": row.phenopackets_count or 0,
        "users": row.users_count or 0,
        "publications_cached": row.publications_cached or 0,
    }


async def fetch_publication_sync_stats(db: AsyncSession) -> tuple[int, int]:
    """Return ``(cited_pmids, cited_pmids_with_citation)`` for the PubMed sync view."""
    plan = await plan_publication_sync(db, include_fulltext=False)
    return plan.cited, plan.cited_with_citation


async def fetch_last_publication_sync(db: AsyncSession) -> Optional[datetime]:
    """Return the timestamp of the most recently cached PubMed metadata row."""
    result = await db.execute(
        text("SELECT MAX(fetched_at) as last_sync FROM publication_metadata")
    )
    return result.scalar()


async def fetch_vep_sync_stats(db: AsyncSession) -> tuple[int, int]:
    """Return ``(annotatable_variants, annotated_variants)`` for the VEP sync view.

    Both numbers cover the set that the variant sync works on, so ``pending``
    reaches zero when the sync is done.
    """
    result = await db.execute(text(get_variant_sync_status_query()))
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=500, detail="Failed to fetch VEP statistics")
    return (row.total or 0, row.synced or 0)


async def fetch_last_vep_sync(db: AsyncSession) -> Optional[datetime]:
    """Return the timestamp of the most recently cached VEP annotation."""
    result = await db.execute(
        text("SELECT MAX(fetched_at) as last_sync FROM variant_annotations")
    )
    return result.scalar()


# =============================================================================
# /statistics endpoint helpers
# =============================================================================


async def fetch_detailed_statistics(db: AsyncSession) -> dict[str, Any]:
    """Return the full ``/admin/statistics`` payload.

    Keeps the admin endpoint short and makes the SQL reviewable as a
    single unit.
    """
    query = text(
        """
        SELECT
            -- Phenopackets
            (SELECT COUNT(*) FROM phenopackets WHERE deleted_at IS NULL) as phenopackets_total,
            (SELECT COUNT(*) FROM phenopackets WHERE deleted_at IS NOT NULL) as phenopackets_deleted,

            -- Users
            (SELECT COUNT(*) FROM users) as users_total,
            (SELECT COUNT(*) FROM users WHERE is_active = true) as users_active,
            (SELECT COUNT(*) FROM users WHERE role = 'admin') as users_admin,
            (SELECT COUNT(*) FROM users WHERE role = 'curator') as users_curator,

            -- Publications
            (SELECT COUNT(*) FROM publication_metadata) as publications_cached,

            -- Phenopackets with variants
            (SELECT COUNT(*)
             FROM phenopackets
             WHERE deleted_at IS NULL
               AND phenopacket @> '{"interpretations": [{}]}') as phenopackets_with_variants,

            -- Variant annotations cached
            (SELECT COUNT(*) FROM variant_annotations) as variants_cached
        """
    )
    result = await db.execute(query)
    stats = result.fetchone()
    if stats is None:
        raise HTTPException(status_code=500, detail="Failed to fetch statistics")

    unique_variants_query = text(
        """
        SELECT COUNT(DISTINCT vd->>'id') as count
        FROM phenopackets p,
             jsonb_array_elements(p.phenopacket->'interpretations') as interp,
             jsonb_array_elements(interp->'diagnosis'->'genomicInterpretations') as gi,
             LATERAL (
                 SELECT gi->'variantInterpretation'->'variationDescriptor' as vd
             ) vd_lateral
        WHERE vd_lateral.vd IS NOT NULL
          AND vd_lateral.vd->>'id' IS NOT NULL
          AND p.deleted_at IS NULL
        """
    )
    unique_result = await db.execute(unique_variants_query)
    unique_variants_count = int(unique_result.scalar() or 0)
    publications_cited, publications_synced = await fetch_publication_sync_stats(db)
    variants_total, variants_synced = await fetch_vep_sync_stats(db)

    return {
        "phenopackets": {
            "total": stats.phenopackets_total or 0,
            "deleted": stats.phenopackets_deleted or 0,
            "with_variants": stats.phenopackets_with_variants or 0,
        },
        "users": {
            "total": stats.users_total or 0,
            "active": stats.users_active or 0,
            "admins": stats.users_admin or 0,
            "curators": stats.users_curator or 0,
        },
        "publications": {
            "referenced": publications_cited,
            "cached": stats.publications_cached or 0,
            "pending_sync": publications_cited - publications_synced,
        },
        "variants": {
            "unique": unique_variants_count,
            "cached": stats.variants_cached or 0,
            "pending_sync": variants_total - variants_synced,
        },
    }
