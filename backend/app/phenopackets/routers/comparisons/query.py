"""Phenotype distribution query for the comparisons router."""
# ruff: noqa: E501 - SQL queries are more readable when not line-wrapped

from __future__ import annotations

from ..aggregations.sql_fragments import (
    GI_VARIATION_DESCRIPTOR,
    PUBLIC_FILTER_FRAGMENT,
    is_pathogenic_sql,
    variant_class_sql,
    variant_facts_sql,
)


def build_phenotype_distribution_query(
    group1_condition: str, group2_condition: str
) -> str:
    """Assemble the SQL counting *people* per phenotype and group.

    The unit is the person, not the variant or the feature entry: Fisher's exact test
    assumes independent observations, so counting somebody once per variant would
    inflate significance.

    Args:
        group1_condition: SQL over the per-person flags, from :mod:`variant_sql`
        group2_condition: Same for the second group

    Returns:
        SQL yielding one row per phenotype (``hpo_id``, ``hpo_label`` and the number
        of people with the term recorded present / excluded in each group). Every row
        repeats ``group1_count`` and ``group2_count``; when the groups have no
        phenotype at all, a single row with a NULL ``hpo_id`` carries them.
    """
    return f"""
    WITH variants AS (
        SELECT
            r.id AS revision_id,
            vf.sv_type,
            {variant_class_sql("vf")} AS variant_class
        FROM phenopackets p
        JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
        CROSS JOIN LATERAL jsonb_array_elements(r.content_jsonb->'interpretations') AS interp
        CROSS JOIN LATERAL jsonb_array_elements(interp->'diagnosis'->'genomicInterpretations') AS gi
        CROSS JOIN {variant_facts_sql(GI_VARIATION_DESCRIPTOR)} AS vf
        WHERE {PUBLIC_FILTER_FRAGMENT}
          AND {is_pathogenic_sql("gi")}
    ),
    people AS (
        SELECT
            revision_id,
            BOOL_OR(variant_class = 'CNV') AS has_cnv,
            BOOL_OR(variant_class = 'CNV' AND sv_type = 'DEL') AS has_cnv_deletion,
            BOOL_OR(variant_class = 'CNV' AND sv_type = 'DUP') AS has_cnv_duplication,
            BOOL_OR(variant_class = 'Truncating') AS has_truncating
        FROM variants
        GROUP BY revision_id
    ),
    grouped AS (
        SELECT
            revision_id,
            CASE
                WHEN {group1_condition} THEN 1
                WHEN {group2_condition} THEN 2
            END AS group_number
        FROM people
    ),
    group_sizes AS (
        SELECT
            COUNT(*) FILTER (WHERE group_number = 1) AS group1_count,
            COUNT(*) FILTER (WHERE group_number = 2) AS group2_count
        FROM grouped
    ),
    person_phenotypes AS (
        -- One row per person and term. "Present" wins when a person has the term
        -- both present and excluded, e.g. at different visits.
        SELECT
            g.revision_id,
            g.group_number,
            pf->'type'->>'id' AS hpo_id,
            MAX(pf->'type'->>'label') AS hpo_label,
            BOOL_OR(NOT COALESCE((pf->>'excluded')::boolean, false)) AS is_present
        FROM grouped g
        JOIN phenopacket_revisions r ON r.id = g.revision_id
        CROSS JOIN LATERAL jsonb_array_elements(r.content_jsonb->'phenotypicFeatures') AS pf
        WHERE g.group_number IS NOT NULL
          AND pf->'type'->>'id' IS NOT NULL
        GROUP BY g.revision_id, g.group_number, pf->'type'->>'id'
    ),
    phenotypes AS (
        SELECT
            hpo_id,
            COALESCE(MAX(hpo_label), hpo_id) AS hpo_label,
            COUNT(*) FILTER (WHERE group_number = 1 AND is_present) AS group1_present,
            COUNT(*) FILTER (WHERE group_number = 1 AND NOT is_present) AS group1_absent,
            COUNT(*) FILTER (WHERE group_number = 2 AND is_present) AS group2_present,
            COUNT(*) FILTER (WHERE group_number = 2 AND NOT is_present) AS group2_absent
        FROM person_phenotypes
        GROUP BY hpo_id
    )
    SELECT group_sizes.*, phenotypes.*
    FROM group_sizes
    LEFT JOIN phenotypes ON TRUE
    ORDER BY phenotypes.hpo_id
    """
