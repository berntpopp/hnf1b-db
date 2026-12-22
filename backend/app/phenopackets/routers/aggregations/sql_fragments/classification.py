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
    CDS_LENGTH_BP,
    HGVS_C_3_PRIME_UTR,
    HGVS_C_5_PRIME_UTR,
    HGVS_C_CROSSES_EXON_BOUNDARY,
    HGVS_C_INTRONIC,
    HGVS_C_INTRONIC_RANGE,
    HGVS_C_SPLICE_ACCEPTOR,
    HGVS_C_SPLICE_DONOR,
    HGVS_C_START_LOST,
    HGVS_C_STOP_LOST,
    HGVS_C_WHOLE_CDS,
    HGVS_P_FRAMESHIFT,
    HGVS_P_IN_FRAME_INDEL,
    HGVS_P_MISSENSE,
    HGVS_P_NONSENSE,
    HGVS_P_START_LOST,
    HGVS_P_STOP_LOST,
    HGVS_P_SYNONYMOUS,
)
from app.reference.service.constants import HNF1B_CDS_END, HNF1B_CDS_START

from .protein_domain import get_vcf_id_extraction_sql

# Deletions/duplications at least this long are copy-number variants; shorter ones
# are intragenic. HNF1B spans ~59 kb.
CNV_MIN_LENGTH_BP = 50_000

# An in-frame deletion of more than 10% of the 557 residues counts as truncating. This
# is the size at which the ClinGen SVI rules (Abou Tayoun et al. 2018, PMID 30192042)
# still give an in-frame exon loss PVS1_Strong. It covers every in-frame loss of whole
# exons (the smallest, exon 7, has 195 bp), so the class agrees with the one the same
# event gets when it is described by breakpoints.
LARGE_DELETION_MIN_BP = 557 * 3 // 10 + 1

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
# Structural event written as chromosome:start-end:type. No group (substring() would
# return only that) and no bare ":DEL" (text() would read it as a bind parameter).
_BREAKPOINT_NOTATION = "[0-9XY]+:[0-9]{4,}-[0-9]{4,}[:]D[EU][LP]$"


def _reported_c_sql(vd: str) -> str:
    """Return the bare c. notation of a descriptor, without parentheses.

    A descriptor from the typed curation ledger can lack expressions; its reported
    notation is the VRS text definition.
    """
    definition = f"{vd}#>>'{{variation,text,definition}}'"
    return (
        f"translate(COALESCE({_expression_sql(vd, 'hgvs.c', _BARE_C)}, "
        f"substring({definition} FROM '{_BARE_C}')), '()', '')"
    )


def _whole_cds_sql(hgvs_c: str) -> str:
    """Return ``DEL``/``DUP`` when bare c. notation covers the whole CDS, else NULL.

    Such a range runs from exon 1 to exon 9, so it is the whole-gene copy-number
    variant that breakpoints would describe as at least 57 kb.
    """
    return f"upper((regexp_match({hgvs_c}, '{HGVS_C_WHOLE_CDS}'))[6])"


def structural_length_sql(vd: str) -> str:
    """Return the length in bp of a deletion/duplication, or NULL when unknown.

    Read from the ``coordinates`` extension, else from the breakpoints in the
    descriptor id (``var:HNF1B:17:36459258-37832869:DEL``), the VCF expression
    (``17-36459258-37832869-C-<DEL>``) or the ``ga4gh`` expression
    (``17:36459258-37832869:DEL``), else from a label such as ``1.37Mb deletion``. For
    c. notation covering the whole coding sequence it is the genomic span of that.
    Typed documents never have the extension.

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
                        regexp_match({get_vcf_id_extraction_sql(vd)}, '{breakpoints}'),
                        regexp_match({_expression_sql(vd, "ga4gh", _BREAKPOINT_NOTATION)}, '{breakpoints}')
                    ) AS span
                ) breakpoints
            ),
            (substring({vd}->>'label' FROM '^([0-9]+[.]?[0-9]*) ?Mb')::numeric * 1000000)::bigint,
            CASE WHEN {_whole_cds_sql(_reported_c_sql(vd))} IS NOT NULL
                THEN {HNF1B_CDS_END - HNF1B_CDS_START + 1} END
        )"""


def variant_facts_sql(vd: str) -> str:
    """Return a ``LATERAL`` subquery with the facts needed to classify a variant.

    Yields one row with: ``descriptor_id``, ``hgvs_c`` and ``hgvs_p`` (bare notation
    without accession or parentheses), ``sv_type`` (``DEL``/``DUP`` for variants
    described by breakpoints or lacking the whole CDS), ``length_bp``,
    ``indel_net_bases`` (change in coding length of an exonic indel),
    ``deleted_coding_bases`` (size of an exonic deletion, from c. or p. notation),
    ``spans_exon`` (both ends intronic, exon in between), ``vep_impact`` and
    ``vep_consequence``.

    VEP data comes from the ``variant_annotations`` table, falling back to the
    ``vep_annotation`` extension that older documents carry.

    Args:
        vd: SQL expression for the variationDescriptor.

    Returns:
        SQL to place in a FROM list; the caller supplies the alias.
    """
    symbolic = "[:-]<?(DEL|DUP)>?$"
    # Nine digits at most: a mistyped position must not overflow the arithmetic.
    c_indel = "^c\\.(\\d{1,9})(_(\\d{1,9}))?(delins|del|dup|ins)([ACGT]*)$"
    # The end may lie in the 3'UTR (``c.1207_*50del``): the CDS is lost to its end.
    c_deleted = "^c\\.(\\d{1,9})_(\\*\\d+|(\\d{1,9}))del"
    p_deleted = "^p\\.[A-Za-z]{1,3}(\\d{1,9})_[A-Za-z*]{1,3}(\\d{1,9})del"
    text_definition = f"{vd}#>>'{{variation,text,definition}}'"
    return f"""LATERAL (
        SELECT
            raw.descriptor_id,
            raw.hgvs_c,
            raw.hgvs_p,
            COALESCE(
                (regexp_match(raw.descriptor_id, '{symbolic}'))[1],
                (regexp_match(raw.vcf_id, '{symbolic}'))[1],
                (regexp_match(raw.breakpoint_notation, '{symbolic}'))[1],
                {_whole_cds_sql("raw.hgvs_c")},
                -- Only without notation: its verdict must not depend on VEP.
                CASE WHEN raw.hgvs_c IS NULL AND raw.hgvs_p IS NULL THEN
                    CASE
                        WHEN COALESCE(va.most_severe_consequence, raw.ext_consequence) = 'transcript_ablation' THEN 'DEL'
                        WHEN COALESCE(va.most_severe_consequence, raw.ext_consequence) = 'transcript_amplification' THEN 'DUP'
                        WHEN lower(raw.structural_label) = 'deletion' THEN 'DEL'
                        WHEN lower(raw.structural_label) = 'duplication' THEN 'DUP'
                    END
                END
            ) AS sv_type,
            raw.length_bp,
            CASE raw.indel[4]
                WHEN 'ins' THEN NULLIF(length(raw.indel[5]), 0)
                WHEN 'delins' THEN NULLIF(length(raw.indel[5]), 0) - raw.indel_span
                ELSE raw.indel_span
            END AS indel_net_bases,
            GREATEST(
                COALESCE(NULLIF(raw.deleted_c[3], '')::bigint, {CDS_LENGTH_BP}) - raw.deleted_c[1]::bigint + 1,
                (raw.deleted_p[2]::bigint - raw.deleted_p[1]::bigint + 1) * 3
            ) AS deleted_coding_bases,
            COALESCE(
                raw.intronic[1] <> raw.intronic[3]
                AND NOT (
                    raw.intronic[3]::bigint = raw.intronic[1]::bigint + 1
                    AND raw.intronic[2] = '+' AND raw.intronic[4] = '-'
                ), FALSE
            ) AS spans_exon,
            COALESCE(va.impact, raw.ext_impact) AS vep_impact,
            COALESCE(va.most_severe_consequence, raw.ext_consequence) AS vep_consequence
        FROM (
            SELECT
                base.*,
                COALESCE(base.indel[3], base.indel[1])::bigint - base.indel[1]::bigint + 1 AS indel_span
            FROM (
                SELECT
                    notation.*,
                    regexp_match(notation.hgvs_c, '{c_indel}') AS indel,
                    regexp_match(notation.hgvs_c, '{c_deleted}') AS deleted_c,
                    regexp_match(notation.hgvs_p, '{p_deleted}') AS deleted_p,
                    regexp_match(notation.hgvs_c, '{HGVS_C_INTRONIC_RANGE}') AS intronic
                FROM (
                    SELECT
                        {vd}->>'id' AS descriptor_id,
                        {_reported_c_sql(vd)} AS hgvs_c,
                        translate(COALESCE({_expression_sql(vd, "hgvs.p", _BARE_P)}, substring({text_definition} FROM '{_BARE_P}')), '()', '') AS hgvs_p,
                        {get_vcf_id_extraction_sql(vd)} AS vcf_id,
                        {_expression_sql(vd, "ga4gh", _BREAKPOINT_NOTATION)} AS breakpoint_notation,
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

    HGVS decides first, because it is present in the document itself: what it states
    (a premature stop, a frameshift, a lost splice site, start codon or exon, a
    substituted residue) does not change when VEP annotations are synced. Without a
    p. notation, HIGH impact from VEP then overrules what can only be inferred: an
    indel that keeps the reading frame can still create a stop codon. Without evidence
    of truncation the class is Non-truncating.

    Deletions are judged by what is lost, whether given as breakpoints or notation:
    the whole coding sequence is a CNV; a whole exon, or more than 10% of the protein
    even in frame, is truncating (see ``LARGE_DELETION_MIN_BP``).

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
          OR {c} ~ '{HGVS_C_CROSSES_EXON_BOUNDARY}'
          OR {facts}.spans_exon THEN 'Truncating'
        WHEN {p} ~ '{HGVS_P_SYNONYMOUS}' THEN 'Non-truncating'
        WHEN {p} ~ '{HGVS_P_START_LOST}'
          OR {c} ~ '{HGVS_C_START_LOST}' THEN 'Truncating'
        WHEN {p} ~ '{HGVS_P_STOP_LOST}' THEN 'Non-truncating'
        WHEN {p} ~ '{HGVS_P_FRAMESHIFT}'
          OR {p} ~ '{HGVS_P_NONSENSE}'
          OR {facts}.deleted_coding_bases >= {LARGE_DELETION_MIN_BP} THEN 'Truncating'
        WHEN {p} ~ '{HGVS_P_MISSENSE}'
          OR {p} ~ '{HGVS_P_IN_FRAME_INDEL}' THEN 'Non-truncating'
        WHEN {c} ~ '{HGVS_C_INTRONIC}'
          OR {c} ~ '{HGVS_C_5_PRIME_UTR}'
          OR {c} ~ '{HGVS_C_3_PRIME_UTR}'
          OR {c} ~ '{HGVS_C_STOP_LOST}' THEN 'Non-truncating'
        WHEN {facts}.indel_net_bases % 3 <> 0 THEN 'Truncating'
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
        WHEN {_whole_cds_sql(_reported_c_sql("vd"))} = 'DEL'
            THEN 'Copy Number Loss'
        WHEN {_whole_cds_sql(_reported_c_sql("vd"))} = 'DUP'
            THEN 'Copy Number Gain'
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
    (
        SELECT CASE
            WHEN hgvs_c ~ 'del[A-Z]*ins' THEN 'indel'
            WHEN hgvs_c ~ 'ins' THEN 'insertion'
            WHEN hgvs_c ~ 'del' THEN 'deletion'
            WHEN hgvs_c ~ 'dup' THEN 'duplication'
            WHEN hgvs_c ~ 'inv' THEN 'inversion'
            WHEN vd->'vcfRecord'->>'alt' ~ '^<(DEL|DUP|INS|INV|CNV)' THEN 'CNV'
            WHEN hgvs_c ~ '>[ACGT]' THEN 'SNV'
            WHEN vd->>'moleculeContext' = 'genomic' THEN 'SNV'
            ELSE 'OTHER'
        END
        FROM (
            SELECT (
                SELECT elem->>'value'
                FROM jsonb_array_elements(vd->'expressions') elem
                WHERE elem->>'syntax' = 'hgvs.c'
                LIMIT 1
            ) AS hgvs_c
        ) notation
    )
)
"""
