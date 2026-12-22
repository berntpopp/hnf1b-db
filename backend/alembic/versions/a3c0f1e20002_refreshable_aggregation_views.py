"""Make ``refresh_all_aggregation_views()`` work again.

``f1f422b00008`` recreated ``mv_summary_statistics`` with a unique index on the
constant expression ``((1))``. PostgreSQL accepts only plain-column unique
indexes for ``REFRESH ... CONCURRENTLY``, so the function always failed and
rolled back the other three views with it: dashboard statistics froze at the
moment of the migration. Nothing reads ``mv_summary_statistics``, so it goes.

Revision ID: a3c0f1e20002
Revises: a3c0f1e20001
Create Date: 2026-12-22
"""

from __future__ import annotations

from alembic import op

revision = "a3c0f1e20002"
down_revision = "a3c0f1e20001"
branch_labels = None
depends_on = None

_VIEWS = ("mv_feature_aggregation", "mv_disease_aggregation", "mv_sex_distribution")


def _create_refresh_function(views: tuple[str, ...]) -> None:
    statements = "\n".join(
        f"    REFRESH MATERIALIZED VIEW CONCURRENTLY {view};" for view in views
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION refresh_all_aggregation_views()
        RETURNS void AS $$
        BEGIN
        {statements}
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def upgrade() -> None:
    """Drop the view that blocked every refresh and catch the others up."""
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_summary_statistics")
    _create_refresh_function(_VIEWS)
    for view in _VIEWS:
        op.execute(f"REFRESH MATERIALIZED VIEW {view}")


def downgrade() -> None:
    """Recreate the summary view, with an index that still allows refreshes."""
    op.execute(
        """
        CREATE MATERIALIZED VIEW mv_summary_statistics AS
        SELECT
            COUNT(*) as total_phenopackets,
            COUNT(*) FILTER (
                WHERE jsonb_array_length(
                    COALESCE(r.content_jsonb->'interpretations', '[]'::jsonb)
                ) > 0
            ) as with_variants,
            COUNT(*) FILTER (
                WHERE jsonb_array_length(
                    COALESCE(r.content_jsonb->'phenotypicFeatures', '[]'::jsonb)
                ) > 0
            ) as with_features,
            COUNT(*) FILTER (
                WHERE jsonb_array_length(
                    COALESCE(r.content_jsonb->'diseases', '[]'::jsonb)
                ) > 0
            ) as with_diseases,
            COUNT(DISTINCT r.content_jsonb->'subject'->>'id') as unique_subjects,
            NOW() as refreshed_at
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
        WHERE p.deleted_at IS NULL
          AND p.state = 'published'
          AND p.head_published_revision_id IS NOT NULL
          AND r.state = 'published'
          AND p.phenopacket_id NOT LIKE 'e2e-%'
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX ix_mv_summary_statistics_singleton
        ON mv_summary_statistics (refreshed_at)
        """
    )
    _create_refresh_function((*_VIEWS, "mv_summary_statistics"))
