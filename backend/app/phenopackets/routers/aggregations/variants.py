"""Variant aggregation endpoints for phenopackets.

Provides variant statistics by pathogenicity and type.
"""

from typing import List

from .common import (
    AggregationResult,
    APIRouter,
    AsyncSession,
    Depends,
    Query,
    calculate_percentages,
    get_db,
    text,
)
from .sql_fragments import (
    GI_VARIATION_DESCRIPTOR,
    PUBLIC_FILTER_FRAGMENT,
    VARIANT_TYPE_CASE,
    most_severe_classification_sql,
    pathogenicity_sql,
)

router = APIRouter()


@router.get("/variant-pathogenicity", response_model=List[AggregationResult])
async def aggregate_variant_pathogenicity(
    count_mode: str = Query(
        "all",
        pattern="^(all|unique)$",
        description=(
            "Count mode: 'all' (default) counts all variant instances, "
            "'unique' counts distinct variants"
        ),
    ),
    db: AsyncSession = Depends(get_db),
):
    """Get distribution of variant pathogenicity classifications.

    Args:
        count_mode:
            - "all" (default): Count all variant instances across
              phenopackets (e.g., 864 total)
            - "unique": Count only unique variants (deduplicates by
              variant ID)
        db: Database session dependency
    """
    if count_mode == "unique":
        # Each variant counts once, under the class shown in the variant table: the
        # most severe one when reports disagree.
        query = f"""
        WITH unique_variants AS (
            SELECT {most_severe_classification_sql("status")} as classification
            FROM (
                SELECT
                    {GI_VARIATION_DESCRIPTOR}->>'id' as variant_id,
                    {pathogenicity_sql("gi")} as status
                FROM
                    phenopackets p
                    JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
                    jsonb_array_elements(r.content_jsonb->'interpretations') as interp,
                    jsonb_array_elements(
                        interp->'diagnosis'->'genomicInterpretations'
                    ) as gi
                WHERE
                    {GI_VARIATION_DESCRIPTOR}->>'id' IS NOT NULL
                    AND {PUBLIC_FILTER_FRAGMENT}
            ) statuses
            GROUP BY variant_id
        )
        SELECT classification, COUNT(*) as count
        FROM unique_variants
        GROUP BY classification
        ORDER BY count DESC
        """
    else:
        # Count all variant instances (original behavior)
        query = f"""
        SELECT
            {pathogenicity_sql("gi")} as classification,
            COUNT(*) as count
        FROM
            phenopackets p
            JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
            jsonb_array_elements(r.content_jsonb->'interpretations') as interp,
            jsonb_array_elements(interp->'diagnosis'->'genomicInterpretations') as gi
        WHERE
            {PUBLIC_FILTER_FRAGMENT}
        GROUP BY
            classification
        ORDER BY
            count DESC
        """

    result = await db.execute(text(query))
    rows = result.fetchall()

    total = sum(int(row._mapping["count"]) for row in rows)
    rows_with_pct = calculate_percentages(rows, total=total)

    return [
        AggregationResult(
            label=row["classification"] or "NOT_PROVIDED",
            count=int(row["count"]),
            percentage=row["percentage"],
        )
        for row in rows_with_pct
    ]


@router.get("/variant-types", response_model=List[AggregationResult])
async def aggregate_variant_types(
    count_mode: str = Query(
        "all",
        pattern="^(all|unique)$",
        description=(
            "Count mode: 'all' (default) counts all variant instances, "
            "'unique' counts distinct variants"
        ),
    ),
    db: AsyncSession = Depends(get_db),
):
    """Get distribution of variant types (SNV, CNV, etc.).

    Args:
        count_mode:
            - "all" (default): Count all variant instances across
              phenopackets (e.g., 864 total)
            - "unique": Count only unique variants (deduplicates by
              variant ID)
        db: Database session dependency
    """
    if count_mode == "unique":
        # Count unique variants by variant ID
        query = f"""
        WITH variant_types AS (
            SELECT
                vd->>'id' as variant_id,
                MAX({VARIANT_TYPE_CASE}) as variant_type
            FROM
                phenopackets p
                JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
                jsonb_array_elements(r.content_jsonb->'interpretations') as interp,
                jsonb_array_elements(
                    interp->'diagnosis'->'genomicInterpretations'
                ) as gi,
                LATERAL (
                SELECT gi->'variantInterpretation'->'variationDescriptor' as vd
            ) sub
            WHERE
                vd->>'id' IS NOT NULL
                AND {PUBLIC_FILTER_FRAGMENT}
            GROUP BY vd->>'id'
        )
        SELECT
            variant_type,
            COUNT(*) as count
        FROM variant_types
        GROUP BY variant_type
        ORDER BY count DESC
        """
    else:
        # Count all variant instances
        query = f"""
        SELECT
            {VARIANT_TYPE_CASE} as variant_type,
            COUNT(*) as count
        FROM
            phenopackets p
            JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id,
            jsonb_array_elements(r.content_jsonb->'interpretations') as interp,
            jsonb_array_elements(interp->'diagnosis'->'genomicInterpretations') as gi,
            LATERAL (
                SELECT gi->'variantInterpretation'->'variationDescriptor' as vd
            ) sub
        WHERE
            gi->'variantInterpretation'->'variationDescriptor' IS NOT NULL
            AND {PUBLIC_FILTER_FRAGMENT}
        GROUP BY
            variant_type
        ORDER BY
            count DESC
        """

    result = await db.execute(text(query))
    rows = result.fetchall()

    total = sum(int(row._mapping["count"]) for row in rows)
    rows_with_pct = calculate_percentages(rows, total=total)

    return [
        AggregationResult(
            label=row["variant_type"],
            count=int(row["count"]),
            percentage=row["percentage"],
        )
        for row in rows_with_pct
    ]
