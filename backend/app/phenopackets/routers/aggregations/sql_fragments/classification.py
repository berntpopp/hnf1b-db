"""Variant classification SQL fragments.

- :func:`variant_facts_sql` + :func:`variant_class_sql` — the one CNV /
  Truncating / Non-truncating classifier, used by both the survival curves and the
  phenotype comparisons
- ``VARIANT_TYPE_CASE`` — variant-type distribution chart
  (SNV / Deletion / Duplication / Insertion / Indel / CNV gain/loss)
- ``STRUCTURAL_TYPE_CASE`` — all-variants listing page (coarse
  structural type detection)
"""
# ruff: noqa: E501 - SQL queries are more readable when not line-wrapped

from __future__ import annotations

from app.phenopackets.molecular_consequence import (
    HGVS_C_3_PRIME_UTR,
    HGVS_C_5_PRIME_UTR,
    HGVS_C_CROSSES_EXON_BOUNDARY,
    HGVS_C_INTRONIC,
    HGVS_C_SPLICE_ACCEPTOR,
    HGVS_C_SPLICE_DONOR,
    HGVS_C_START_CODON,
    HGVS_P_FRAMESHIFT,
    HGVS_P_IN_FRAME_INDEL,
    HGVS_P_MISSENSE,
    HGVS_P_NONSENSE,
    HGVS_P_START_LOST,
    HGVS_P_STOP_LOST,
    HGVS_P_SYNONYMOUS,
)

from .protein_domain import get_vcf_id_extraction_sql

# Deletions/duplications at least this long are copy-number variants; shorter ones
# are intragenic. HNF1B spans ~59 kb.
CNV_MIN_LENGTH_BP = 50_000

# =============================================================================
# CNV / Truncating / Non-truncating classifier
# =============================================================================


def _expression_sql(vd: str, syntax: str, pattern: str) -> str:
    """Return the first expression of a given syntax, reduced to *pattern*."""
    return f"""(
            SELECT substring(expr->>'value' FROM '{pattern}')
            FROM jsonb_array_elements({vd}->'expressions') AS expr
            WHERE expr->>'syntax' = '{syntax}'
              AND expr->>'value' ~ '{pattern}'
            LIMIT 1
        )"""


def _vep_extension_sql(vd: str, key: str) -> str:
    """Return one field of the ``vep_annotation`` extension stored in a document."""
    return f"""(
            SELECT ext->'value'->>'{key}'
            FROM jsonb_array_elements({vd}->'extensions') AS ext
            WHERE ext->>'name' = 'vep_annotation'
            LIMIT 1
        )"""


# Bare notation inside an expression value. HGVS contains no whitespace.
_BARE_C = "c\\.\\S*"
_BARE_P = "p\\.\\S*"


def structural_length_sql(vd: str) -> str:
    """Return the length in bp of a deletion/duplication, or NULL when unknown.

    Read from the ``coordinates`` extension, else from the breakpoints in the
    descriptor id (``var:HNF1B:17:36459258-37832869:DEL``) or in the VCF expression
    (``17-36459258-37832869-C-<DEL>``), else from a label such as ``1.37Mb deletion``.

    Args:
        vd: SQL expression for the variationDescriptor.
    """
    breakpoints = "([0-9]{4,})-([0-9]{4,})[:-].*(DEL|DUP)>?$"
    return f"""COALESCE(
            (
                SELECT substring(ext#>>'{{value,length}}' FROM '^[0-9]+')::bigint
                FROM jsonb_array_elements({vd}->'extensions') AS ext
                WHERE ext->>'name' = 'coordinates'
                LIMIT 1
            ),
            (
                SELECT span[2]::bigint - span[1]::bigint + 1
                FROM (
                    SELECT COALESCE(
                        regexp_match({vd}->>'id', '{breakpoints}'),
                        regexp_match({get_vcf_id_extraction_sql(vd)}, '{breakpoints}')
                    ) AS span
                ) breakpoints
            ),
            (substring({vd}->>'label' FROM '^([0-9]+[.]?[0-9]*) ?Mb')::numeric * 1000000)::bigint
        )"""


def variant_facts_sql(vd: str) -> str:
    """Return a ``LATERAL`` subquery with the facts needed to classify a variant.

    Yields one row with: ``descriptor_id``, ``hgvs_c`` and ``hgvs_p`` (bare notation
    without accession or parentheses), ``sv_type`` (``DEL``/``DUP`` for variants
    described by breakpoints rather than HGVS), ``length_bp``, ``indel_net_bases``
    (change in coding length of a small exonic indel), ``vep_impact`` and
    ``vep_consequence``.

    VEP data comes from the ``variant_annotations`` table, falling back to the
    ``vep_annotation`` extension that older documents carry.

    Args:
        vd: SQL expression for the variationDescriptor.

    Returns:
        SQL to place in a FROM list; the caller supplies the alias.
    """
    symbolic = "[:-]<?(DEL|DUP)>?$"
    c_indel = "^c\\.(\\d+)(_(\\d+))?(delins|del|dup|ins)([ACGT]*)$"
    # A descriptor from the typed curation ledger has no expressions; its reported
    # notation is the VRS text definition.
    text_definition = f"{vd}#>>'{{variation,text,definition}}'"
    return f"""LATERAL (
        SELECT
            raw.descriptor_id,
            raw.hgvs_c,
            raw.hgvs_p,
            COALESCE(
                (regexp_match(raw.descriptor_id, '{symbolic}'))[1],
                (regexp_match(raw.vcf_id, '{symbolic}'))[1],
                CASE COALESCE(va.most_severe_consequence, raw.ext_consequence)
                    WHEN 'transcript_ablation' THEN 'DEL'
                    WHEN 'transcript_amplification' THEN 'DUP'
                END,
                CASE WHEN raw.hgvs_c IS NULL AND raw.hgvs_p IS NULL THEN
                    CASE lower(raw.structural_label)
                        WHEN 'deletion' THEN 'DEL'
                        WHEN 'duplication' THEN 'DUP'
                    END
                END
            ) AS sv_type,
            raw.length_bp,
            CASE raw.indel[4]
                WHEN 'ins' THEN NULLIF(length(raw.indel[5]), 0)
                WHEN 'delins' THEN NULLIF(length(raw.indel[5]), 0) - raw.indel_span
                ELSE raw.indel_span
            END AS indel_net_bases,
            COALESCE(va.impact, raw.ext_impact) AS vep_impact,
            COALESCE(va.most_severe_consequence, raw.ext_consequence) AS vep_consequence
        FROM (
            SELECT
                base.*,
                COALESCE(base.indel[3], base.indel[1])::bigint - base.indel[1]::bigint + 1 AS indel_span
            FROM (
                SELECT
                    notation.*,
                    regexp_match(notation.hgvs_c, '{c_indel}') AS indel
                FROM (
                    SELECT
                        {vd}->>'id' AS descriptor_id,
                        translate(COALESCE({_expression_sql(vd, "hgvs.c", _BARE_C)}, substring({text_definition} FROM '{_BARE_C}')), '()', '') AS hgvs_c,
                        translate(COALESCE({_expression_sql(vd, "hgvs.p", _BARE_P)}, substring({text_definition} FROM '{_BARE_P}')), '()', '') AS hgvs_p,
                        {get_vcf_id_extraction_sql(vd)} AS vcf_id,
                        {structural_length_sql(vd)} AS length_bp,
                        {vd}->'structuralType'->>'label' AS structural_label,
                        {_vep_extension_sql(vd, "impact")} AS ext_impact,
                        {_vep_extension_sql(vd, "most_severe_consequence")} AS ext_consequence
                ) notation
            ) base
        ) raw
        LEFT JOIN variant_annotations va ON va.variant_id = raw.vcf_id
    )"""


def variant_class_sql(facts: str = "vf") -> str:
    """Return ``'CNV'``, ``'Truncating'`` or ``'Non-truncating'`` for one variant.

    HGVS decides first, because it is present in the document itself: the result must
    not change when VEP annotations are synced. VEP impact is consulted only when the
    notation is silent. Without evidence of truncation the class is Non-truncating.

    Start loss counts as truncating (no normal protein is made, VEP impact HIGH).
    Stop loss does not: the protein is extended, not shortened.

    Args:
        facts: Alias of the :func:`variant_facts_sql` subquery.
    """
    c, p = f"{facts}.hgvs_c", f"{facts}.hgvs_p"
    return f"""CASE
        WHEN {facts}.sv_type IS NOT NULL AND (
            {facts}.length_bp >= {CNV_MIN_LENGTH_BP}
            OR ({facts}.length_bp IS NULL
                AND {facts}.vep_consequence IN ('transcript_ablation', 'transcript_amplification'))
        ) THEN 'CNV'
        WHEN {facts}.sv_type IS NOT NULL THEN 'Truncating'
        WHEN {c} ~ '{HGVS_C_SPLICE_DONOR}'
          OR {c} ~ '{HGVS_C_SPLICE_ACCEPTOR}'
          OR {c} ~ '{HGVS_C_CROSSES_EXON_BOUNDARY}' THEN 'Truncating'
        WHEN {p} ~ '{HGVS_P_SYNONYMOUS}' THEN 'Non-truncating'
        WHEN {p} ~ '{HGVS_P_START_LOST}' THEN 'Truncating'
        WHEN {p} ~ '{HGVS_P_STOP_LOST}' THEN 'Non-truncating'
        WHEN {p} ~ '{HGVS_P_FRAMESHIFT}'
          OR {p} ~ '{HGVS_P_NONSENSE}' THEN 'Truncating'
        WHEN {p} ~ '{HGVS_P_MISSENSE}'
          OR {p} ~ '{HGVS_P_IN_FRAME_INDEL}' THEN 'Non-truncating'
        WHEN {c} ~ '{HGVS_C_START_CODON}' THEN 'Truncating'
        WHEN {c} ~ '{HGVS_C_INTRONIC}'
          OR {c} ~ '{HGVS_C_5_PRIME_UTR}'
          OR {c} ~ '{HGVS_C_3_PRIME_UTR}' THEN 'Non-truncating'
        WHEN {facts}.indel_net_bases % 3 <> 0 THEN 'Truncating'
        WHEN {facts}.indel_net_bases % 3 = 0 THEN 'Non-truncating'
        WHEN {facts}.vep_impact = 'HIGH'
          AND {facts}.vep_consequence IS DISTINCT FROM 'stop_lost' THEN 'Truncating'
        ELSE 'Non-truncating'
    END"""


def is_missense_sql(facts: str = "vf") -> str:
    """Return a predicate selecting single amino-acid substitutions.

    Start loss, stop loss, stop gain and synonymous changes share the
    ``p.Xxx123Yyy`` shape and are excluded.

    Args:
        facts: Alias of the :func:`variant_facts_sql` subquery.
    """
    p = f"{facts}.hgvs_p"
    excluded = (
        HGVS_P_SYNONYMOUS,
        HGVS_P_START_LOST,
        HGVS_P_STOP_LOST,
        HGVS_P_NONSENSE,
    )
    clauses = " ".join(f"AND {p} !~ '{pattern}'" for pattern in excluded)
    return f"({facts}.sv_type IS NULL AND {p} ~ '{HGVS_P_MISSENSE}' {clauses})"


# =============================================================================
# Variant Type CASE Expression (variant aggregation chart)
# =============================================================================

VARIANT_TYPE_CASE = f"""
    CASE
        -- Large structural variants
        WHEN vd->'structuralType'->>'label' IN ('deletion', 'duplication') THEN
            CASE
                WHEN {structural_length_sql("vd")} >= {CNV_MIN_LENGTH_BP} THEN
                    CASE
                        WHEN vd->'structuralType'->>'label' = 'deletion'
                            THEN 'Copy Number Loss'
                        ELSE 'Copy Number Gain'
                    END
                -- Intragenic structural variants
                WHEN vd->'structuralType'->>'label' = 'deletion'
                    THEN 'Deletion'
                ELSE 'Duplication'
            END
        -- Small variants: detect type from c. notation
        WHEN vd->'structuralType'->>'label' IS NULL THEN
            CASE
                -- Indel: delins pattern
                WHEN EXISTS (
                    SELECT 1 FROM jsonb_array_elements(vd->'expressions') elem
                    WHERE elem->>'syntax' = 'hgvs.c'
                    AND elem->>'value' ~ 'delins'
                ) THEN 'Indel'
                -- Small deletion
                WHEN EXISTS (
                    SELECT 1 FROM jsonb_array_elements(vd->'expressions') elem
                    WHERE elem->>'syntax' = 'hgvs.c'
                    AND elem->>'value' ~ 'del'
                ) THEN 'Deletion'
                -- Duplication
                WHEN EXISTS (
                    SELECT 1 FROM jsonb_array_elements(vd->'expressions') elem
                    WHERE elem->>'syntax' = 'hgvs.c'
                    AND elem->>'value' ~ 'dup'
                ) THEN 'Duplication'
                -- Insertion
                WHEN EXISTS (
                    SELECT 1 FROM jsonb_array_elements(vd->'expressions') elem
                    WHERE elem->>'syntax' = 'hgvs.c'
                    AND elem->>'value' ~ 'ins'
                ) THEN 'Insertion'
                -- SNV: substitution pattern
                WHEN EXISTS (
                    SELECT 1 FROM jsonb_array_elements(vd->'expressions') elem
                    WHERE elem->>'syntax' = 'hgvs.c'
                    AND elem->>'value' ~ '>[ACGT]'
                ) THEN 'SNV'
                ELSE 'NA'
            END
        ELSE 'NA'
    END
"""


# =============================================================================
# Structural Type CASE Expression (All Variants listing)
# =============================================================================

STRUCTURAL_TYPE_CASE = """
COALESCE(
    vd->'structuralType'->>'label',
    CASE
        WHEN (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) ~ 'del[A-Z]*ins' THEN 'indel'
        WHEN (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) ~ 'ins' AND (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) !~ 'del' THEN 'insertion'
        WHEN (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) ~ 'del' AND (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) !~ 'ins' THEN 'deletion'
        WHEN (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) ~ 'dup' THEN 'duplication'
        WHEN (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) ~ 'inv' THEN 'inversion'
        WHEN vd->'vcfRecord'->>'alt' ~ '^<(DEL|DUP|INS|INV|CNV)' THEN 'CNV'
        WHEN (
            SELECT elem->>'value'
            FROM jsonb_array_elements(vd->'expressions') elem
            WHERE elem->>'syntax' = 'hgvs.c'
            LIMIT 1
        ) ~ '>[ACGT]' THEN 'SNV'
        WHEN vd->>'moleculeContext' = 'genomic' THEN 'SNV'
        ELSE 'OTHER'
    END,
    vd->'molecularConsequences'->0->>'label'
)
"""


VALID_STRUCTURAL_TYPES = frozenset(
    {"SNV", "deletion", "duplication", "insertion", "indel", "inversion", "CNV"}
)


def get_structural_type_filter(variant_type: str) -> str:
    """Generate a SQL WHERE clause filtering by structural type.

    Uses :data:`STRUCTURAL_TYPE_CASE` as the single source of truth
    so the filter always matches the display classification. Returns
    an empty string for unknown types so the caller can treat it as
    "no filter".
    """
    if variant_type not in VALID_STRUCTURAL_TYPES:
        return ""
    return f"({STRUCTURAL_TYPE_CASE}) = '{variant_type}'"
