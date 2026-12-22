"""Count people, not entries, in the feature and disease views.

A person can have one HPO term several times, e.g. at different visits. The views
counted every entry, so ``present + absent`` could exceed the cohort and
``not_reported`` was too low. Now each person has one status per term; present wins.
``mv_disease_aggregation`` gets the same unit, one row per disease id instead of one
per label spelling, and no longer counts diseases recorded as excluded.

Revision ID: a2c0d1e2f302
Revises: a6c0f00d1a01
Create Date: 2026-12-22
"""

from __future__ import annotations

from alembic import op

revision = "a2c0d1e2f302"
down_revision = "a6c0f00d1a01"
branch_labels = None
depends_on = None

_PUBLIC = """
    p.deleted_at IS NULL
    AND p.state = 'published'
    AND p.head_published_revision_id IS NOT NULL
    AND r.state = 'published'
    AND p.phenopacket_id NOT LIKE 'e2e-%'
"""

_FEATURES_BY_PERSON = f"""
    SELECT hpo_id, MIN(label) AS label,
        COUNT(*) FILTER (WHERE is_present) AS present_count,
        COUNT(*) FILTER (WHERE NOT is_present) AS absent_count
    FROM (
        SELECT
            r.id,
            feature->'type'->>'id' AS hpo_id,
            MIN(feature->'type'->>'label') AS label,
            BOOL_OR(NOT COALESCE((feature->>'excluded')::boolean, false)) AS is_present
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
            jsonb_array_elements(r.content_jsonb->'phenotypicFeatures') AS feature
        WHERE {_PUBLIC} AND feature->'type'->>'id' IS NOT NULL
        GROUP BY r.id, feature->'type'->>'id'
    ) statuses
    GROUP BY hpo_id
"""

_FEATURES_BY_ENTRY = f"""
    SELECT
        feature->'type'->>'id' AS hpo_id,
        MIN(feature->'type'->>'label') AS label,
        SUM(CASE WHEN NOT COALESCE((feature->>'excluded')::boolean, false)
            THEN 1 ELSE 0 END) AS present_count,
        SUM(CASE WHEN COALESCE((feature->>'excluded')::boolean, false)
            THEN 1 ELSE 0 END) AS absent_count
    FROM phenopackets p
    JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
        jsonb_array_elements(r.content_jsonb->'phenotypicFeatures') AS feature
    WHERE {_PUBLIC}
    GROUP BY feature->'type'->>'id'
"""

_DISEASES_BY_PERSON = f"""
    SELECT
        disease->'term'->>'id' AS disease_id,
        MIN(disease->'term'->>'label') AS label,
        COUNT(DISTINCT p.id) AS count
    FROM phenopackets p
    JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
        jsonb_array_elements(r.content_jsonb->'diseases') AS disease
    WHERE {_PUBLIC}
        AND disease->'term'->>'id' IS NOT NULL
        AND NOT COALESCE((disease->>'excluded')::boolean, false)
    GROUP BY disease->'term'->>'id'
"""

_DISEASES_BY_ENTRY = f"""
    SELECT
        disease->'term'->>'id' AS disease_id,
        disease->'term'->>'label' AS label,
        COUNT(*) AS count
    FROM phenopackets p
    JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
        jsonb_array_elements(r.content_jsonb->'diseases') AS disease
    WHERE {_PUBLIC}
    GROUP BY disease->'term'->>'id', disease->'term'->>'label'
"""


def _create_views(features: str, diseases: str) -> None:
    """Recreate both views; the refresh function refers to them by name."""
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_feature_aggregation")
    op.execute(
        f"""
        CREATE MATERIALIZED VIEW mv_feature_aggregation AS
        WITH total_phenopackets AS (
            SELECT COUNT(*) AS total
            FROM phenopackets p
            JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
            WHERE {_PUBLIC}
        ),
        feature_counts AS ({features})
        SELECT
            fc.hpo_id,
            fc.label,
            fc.present_count::integer,
            fc.absent_count::integer,
            (tp.total - fc.present_count - fc.absent_count)::integer
                AS not_reported_count,
            tp.total::integer AS total_phenopackets,
            CASE WHEN tp.total > 0
                THEN ROUND((fc.present_count::numeric / tp.total) * 100, 2)
                ELSE 0
            END AS present_percentage,
            NOW() AS refreshed_at
        FROM feature_counts fc, total_phenopackets tp
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ix_mv_feature_aggregation_hpo_id_label "
        "ON mv_feature_aggregation (hpo_id, label)"
    )
    op.execute(
        "CREATE INDEX ix_mv_feature_aggregation_present_count "
        "ON mv_feature_aggregation (present_count DESC)"
    )

    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_disease_aggregation")
    op.execute(
        f"""
        CREATE MATERIALIZED VIEW mv_disease_aggregation AS
        WITH disease_counts AS ({diseases}),
        total_diseases AS (SELECT SUM(count) AS total FROM disease_counts)
        SELECT
            dc.disease_id,
            dc.label,
            dc.count::integer,
            CASE WHEN td.total > 0
                THEN ROUND((dc.count::numeric / td.total) * 100, 2)
                ELSE 0
            END AS percentage,
            NOW() AS refreshed_at
        FROM disease_counts dc, total_diseases td
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ix_mv_disease_aggregation_disease_id_label "
        "ON mv_disease_aggregation (disease_id, label)"
    )


def upgrade() -> None:
    """Count each person once per term."""
    _create_views(_FEATURES_BY_PERSON, _DISEASES_BY_PERSON)


def downgrade() -> None:
    """Count every entry again."""
    _create_views(_FEATURES_BY_ENTRY, _DISEASES_BY_ENTRY)
