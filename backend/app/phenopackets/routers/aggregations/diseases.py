"""Disease aggregation endpoints for phenopackets.

Aggregates phenopackets by disease and kidney disease stages.
Uses materialized views when available for O(1) performance.
"""

from typing import List

from pydantic import BaseModel, Field

from .common import (
    AggregationResult,
    APIRouter,
    AsyncSession,
    Depends,
    calculate_percentages,
    check_materialized_view_exists,
    get_db,
    logger,
    settings,
    text,
)
from .sql_fragments import PUBLIC_FILTER_FRAGMENT, has_feature_sql

router = APIRouter()


class CkdSummary(BaseModel):
    """People with CKD, without CKD, and not assessed for it."""

    present: int = Field(
        ..., description="People with at least one CKD term recorded as present"
    )
    absent: int = Field(
        ..., description="People whose CKD terms are all recorded as excluded"
    )
    not_reported: int = Field(..., description="People without any CKD term")
    total: int = Field(..., description="All published people")


@router.get("/by-disease", response_model=List[AggregationResult])
async def aggregate_by_disease(
    db: AsyncSession = Depends(get_db),
):
    """Aggregate phenopackets by disease.

    Uses materialized views when available for O(1) performance,
    falling back to published-head live queries.
    """
    if await check_materialized_view_exists(db, "mv_disease_aggregation"):
        logger.debug("Using materialized view for disease aggregation")
        result = await db.execute(
            text("""
                SELECT disease_id, label, count
                FROM mv_disease_aggregation
                ORDER BY count DESC
            """)
        )
        rows = result.mappings().all()
        total = sum(int(row["count"]) for row in rows)
        rows_with_pct = calculate_percentages(rows, total=total)
        return [
            AggregationResult(
                label=row["label"] or row["disease_id"],
                count=int(row["count"]),
                percentage=row["percentage"],
                details={"disease_id": row["disease_id"]},
            )
            for row in rows_with_pct
        ]

    logger.debug("Reading published-head disease aggregation via live query")
    query = """
    SELECT
        disease->'term'->>'id' as disease_id,
        disease->'term'->>'label' as label,
        COUNT(*) as count
    FROM
        phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
        jsonb_array_elements(r.content_jsonb->'diseases') as disease
    WHERE
        p.deleted_at IS NULL
        AND p.state = 'published'
        AND p.head_published_revision_id IS NOT NULL
        AND p.phenopacket_id NOT LIKE 'e2e-%'
    GROUP BY
        disease->'term'->>'id',
        disease->'term'->>'label'
    ORDER BY
        count DESC
    """

    result = await db.execute(text(query))
    rows = result.mappings().all()

    total = sum(int(row["count"]) for row in rows)
    rows_with_pct = calculate_percentages(rows, total=total)

    return [
        AggregationResult(
            label=row["label"] or row["disease_id"],
            count=int(row["count"]),
            percentage=row["percentage"],
            details={"disease_id": row["disease_id"]},
        )
        for row in rows_with_pct
    ]


@router.get("/kidney-stages", response_model=List[AggregationResult])
async def aggregate_kidney_stages(
    db: AsyncSession = Depends(get_db),
):
    """Get distribution of kidney disease stages.

    The cohort encodes CKD stages as STANDALONE HPO feature terms (HP:0012623
    Stage 1 … HP:0003774 Stage 5, plus HP:0012622 unspecified CKD) — NOT as a
    ``Stage`` modifier on a single CKD feature. This aggregates the present
    occurrences of those terms (``settings.hpo_terms.ckd_stages``), using the same
    present-count semantics as /by-feature so the two reconcile. ``percentage`` is
    each stage's share of all staged-CKD annotations.
    """
    stage_ids: list[str] = settings.hpo_terms.ckd_stages
    # Named placeholders (:stage_0 …) for the IN-list. The ids are server-side
    # config constants, but parameterising keeps the query injection-safe.
    placeholders = ", ".join(f":stage_{i}" for i in range(len(stage_ids)))
    params = {f"stage_{i}": sid for i, sid in enumerate(stage_ids)}

    query = f"""
    SELECT
        feature->'type'->>'id' as hpo_id,
        MIN(feature->'type'->>'label') as label,
        COUNT(*) as count
    FROM
        phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
        jsonb_array_elements(r.content_jsonb->'phenotypicFeatures') as feature
    WHERE
        p.deleted_at IS NULL
        AND p.state = 'published'
        AND p.head_published_revision_id IS NOT NULL
        AND p.phenopacket_id NOT LIKE 'e2e-%'
        AND feature->'type'->>'id' IN ({placeholders})
        AND NOT COALESCE((feature->>'excluded')::boolean, false)
    GROUP BY
        feature->'type'->>'id'
    ORDER BY
        hpo_id
    """

    result = await db.execute(text(query), params)
    rows = result.mappings().all()

    total = sum(int(row["count"]) for row in rows)
    rows_with_pct = calculate_percentages(rows, total=total)

    return [
        AggregationResult(
            label=row["label"] or row["hpo_id"],
            count=int(row["count"]),
            percentage=row["percentage"],
            hpo_id=row["hpo_id"],
        )
        for row in rows_with_pct
    ]


@router.get("/ckd-summary", response_model=CkdSummary)
async def get_ckd_summary(db: AsyncSession = Depends(get_db)):
    """Count distinct people with chronic kidney disease of any stage.

    The stages are separate HPO terms, and one person can have several of them or be
    in only one: neither the sum nor the maximum of the per-stage counts is the number
    of people. Each person falls into exactly one of ``present``, ``absent`` and
    ``not_reported``. Prevalence among assessed people is
    ``present / (present + absent)``.
    """
    content = "r.content_jsonb"
    result = await db.execute(
        text(
            f"""
            SELECT
                COUNT(*) FILTER (WHERE present) AS present,
                COUNT(*) FILTER (WHERE assessed AND NOT present) AS absent,
                COUNT(*) FILTER (WHERE NOT assessed) AS not_reported,
                COUNT(*) AS total
            FROM (
                SELECT
                    {has_feature_sql("ckd_terms", present_only=True, content=content)}
                        AS present,
                    {has_feature_sql("ckd_terms", present_only=False, content=content)}
                        AS assessed
                FROM phenopackets p
                JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
                WHERE {PUBLIC_FILTER_FRAGMENT}
            ) people
            """
        ),
        {"ckd_terms": settings.hpo_terms.ckd_stages},
    )
    return CkdSummary(**result.mappings().one())
