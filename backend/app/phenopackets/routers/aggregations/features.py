"""Feature aggregation endpoint for phenopackets.

Aggregates phenopackets by phenotypic features (HPO terms).
"""

from typing import List

from .common import (
    AggregationResult,
    APIRouter,
    AsyncSession,
    Depends,
    calculate_percentages,
    check_materialized_view_exists,
    get_db,
    logger,
    text,
)
from .sql_fragments import PUBLIC_FILTER_FRAGMENT

router = APIRouter()

# Same result as the materialized view mv_feature_aggregation; change them together.
# People are grouped by term id only: one id can appear with several label spellings.
_LIVE_QUERY = f"""
    WITH people AS (
        SELECT r.id AS revision_id, r.content_jsonb
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
        WHERE {PUBLIC_FILTER_FRAGMENT}
    ),
    statuses AS (
        SELECT
            people.revision_id,
            feature->'type'->>'id' AS hpo_id,
            MIN(feature->'type'->>'label') AS label,
            BOOL_OR(NOT COALESCE((feature->>'excluded')::boolean, false)) AS is_present
        FROM people,
            jsonb_array_elements(people.content_jsonb->'phenotypicFeatures') AS feature
        WHERE feature->'type'->>'id' IS NOT NULL
        GROUP BY people.revision_id, feature->'type'->>'id'
    )
    SELECT
        hpo_id,
        MIN(label) AS label,
        COUNT(*) FILTER (WHERE is_present) AS present_count,
        COUNT(*) FILTER (WHERE NOT is_present) AS absent_count,
        (SELECT COUNT(*) FROM people) - COUNT(*) AS not_reported_count
    FROM statuses
    GROUP BY hpo_id
    ORDER BY present_count DESC, hpo_id
"""


@router.get("/by-feature", response_model=List[AggregationResult])
async def aggregate_by_feature(
    db: AsyncSession = Depends(get_db),
):
    """Aggregate phenopackets by phenotypic features.

    The unit is the person. Each person has one status per term, so the three counts
    add up to the number of published people:
    - present_count: People with the feature recorded as present at least once
    - absent_count: People with the feature recorded only as absent (excluded=true)
    - not_reported_count: People without this feature reported

    The main 'count' field represents present_count for backwards compatibility.

    Uses materialized views when available for O(1) performance,
    falling back to published-head live queries.
    """
    if await check_materialized_view_exists(db, "mv_feature_aggregation"):
        logger.debug("Using materialized view for feature aggregation")
        query = """
            SELECT hpo_id, label, present_count, absent_count, not_reported_count
            FROM mv_feature_aggregation
            ORDER BY present_count DESC, hpo_id
        """
    else:
        logger.debug("Reading published-head feature aggregation via live query")
        query = _LIVE_QUERY

    rows = (await db.execute(text(query))).mappings().all()
    total = sum(int(row["present_count"]) for row in rows)
    rows_with_pct = calculate_percentages(rows, total=total, count_key="present_count")

    return [
        AggregationResult(
            label=row["label"] or row["hpo_id"],
            count=int(row["present_count"]),
            percentage=row["percentage"],
            hpo_id=row["hpo_id"],
            details={
                "hpo_id": row["hpo_id"],
                "present_count": int(row["present_count"]),
                "absent_count": int(row["absent_count"]),
                "not_reported_count": int(row["not_reported_count"]),
            },
        )
        for row in rows_with_pct
    ]
