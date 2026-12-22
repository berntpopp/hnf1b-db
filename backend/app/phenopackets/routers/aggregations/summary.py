"""Summary statistics endpoint for phenopackets aggregations.

Provides lightweight statistics for the home page dashboard.
"""

from typing import Dict

from .common import APIRouter, AsyncSession, Depends, get_db, text
from .sql_fragments import GI_VARIATION_DESCRIPTOR, PUBLIC_FILTER_FRAGMENT

router = APIRouter()


@router.get("/summary", response_model=Dict[str, int])
async def get_summary_statistics(db: AsyncSession = Depends(get_db)):
    """Get lightweight summary statistics for home page.

    Returns:
        Dictionary with counts:
        - total_phenopackets: Total number of phenopackets
        - with_variants: Phenopackets containing interpretations
        - distinct_hpo_terms: Number of unique HPO terms used
        - distinct_publications: Unique PMID-prefixed publication references only
          (matches GET /publications/.total)
        - distinct_sources: Unique external references of ANY kind (PMIDs plus
          internal/non-PMID cohort sources); >= distinct_publications
        - distinct_variants: Number of unique genetic variants
        - male: Number of male subjects
        - female: Number of female subjects
        - unknown_sex: Number of subjects with unknown sex

    All counts exclude synthetic e2e-* fixtures.
    """
    # One query, so that every count describes the same snapshot and the documents
    # are read only once.
    result = await db.execute(
        text(
            f"""
            WITH heads AS MATERIALIZED (
                SELECT
                    r.content_jsonb->'subject'->>'sex' AS sex,
                    r.content_jsonb->'interpretations' AS interpretations,
                    r.content_jsonb->'phenotypicFeatures' AS features,
                    r.content_jsonb->'metaData'->'externalReferences' AS refs
                FROM phenopackets p
                JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
                WHERE {PUBLIC_FILTER_FRAGMENT}
            ),
            sources AS (
                SELECT DISTINCT ext_ref->>'id' AS id
                FROM heads, jsonb_array_elements(refs) AS ext_ref
            )
            SELECT
                (SELECT COUNT(*) FROM heads) AS total_phenopackets,
                (SELECT COUNT(*) FROM heads
                 WHERE jsonb_array_length(interpretations) > 0) AS with_variants,
                (SELECT COUNT(DISTINCT feature->'type'->>'id')
                 FROM heads, jsonb_array_elements(features) AS feature)
                    AS distinct_hpo_terms,
                -- PMIDs only, like GET /publications/.total
                (SELECT COUNT(id) FROM sources WHERE id LIKE 'PMID:%')
                    AS distinct_publications,
                -- PMIDs plus internal cohort references
                (SELECT COUNT(id) FROM sources) AS distinct_sources,
                -- By descriptor id: CNVs with different breakpoints are different
                (SELECT COUNT(DISTINCT {GI_VARIATION_DESCRIPTOR}->>'id')
                 FROM heads,
                      jsonb_array_elements(interpretations) AS interp,
                      jsonb_array_elements(
                          interp->'diagnosis'->'genomicInterpretations'
                      ) AS gi)
                    AS distinct_variants,
                (SELECT COUNT(*) FROM heads WHERE sex = 'MALE') AS male,
                (SELECT COUNT(*) FROM heads WHERE sex = 'FEMALE') AS female,
                (SELECT COUNT(*) FROM heads
                 WHERE sex IS NULL OR sex NOT IN ('MALE', 'FEMALE')) AS unknown_sex
            """
        )
    )
    return dict(result.mappings().one())
