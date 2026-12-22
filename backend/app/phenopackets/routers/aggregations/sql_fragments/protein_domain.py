"""HNF1B protein-domain classification SQL helpers.

Extracted during Wave 4 from ``aggregations/sql_fragments.py``. Used
by the protein-domain survival analysis handler to bucket missense
variants into the three functional domains of HNF1B (POU-S, POU-H,
TAD) based on amino-acid position parsed from the HGVS.p notation.

Reference: UniProt P35680, doi:10.3390/ijms251910609.
"""

from __future__ import annotations

from typing import cast

from app.reference.service.constants import HNF1B_DOMAINS

# =============================================================================
# Protein Domain Constants (HNF1B)
# =============================================================================

# Amino-acid ranges by full and short name, e.g. "POU-Specific Domain" and "POU-S".
# The reference module owns the numbers (UniProt P35680).
DOMAIN_RANGES: dict[str, tuple[int, int]] = {
    cast(str, domain[key]): (cast(int, domain["start"]), cast(int, domain["end"]))
    for domain in HNF1B_DOMAINS
    for key in ("name", "short_name")
}


def _domain(short_name: str, label: str, description: str) -> dict[str, int | str]:
    start, end = DOMAIN_RANGES[short_name]
    return {"start": start, "end": end, "label": label, "description": description}


# Domains compared in the survival analysis.
HNF1B_PROTEIN_DOMAINS: dict[str, dict[str, int | str]] = {
    "POU-S": _domain(
        "POU-S", "POU-S (DNA Binding 1)", "POU-specific domain for DNA binding"
    ),
    "POU-H": _domain(
        "POU-H", "POU-H (DNA Binding 2)", "POU-homeodomain for DNA binding"
    ),
    "TAD": _domain(
        "TAD",
        "TAD (Transactivation)",
        "C-terminal transactivation domain for coactivator recruitment",
    ),
}


def get_amino_acid_position_sql(hgvs_p: str = "vf.hgvs_p") -> str:
    """Generate SQL extracting the residue number (``p.Arg177Cys`` -> ``177``).

    Args:
        hgvs_p: SQL expression holding the protein notation.
    """
    return f"(regexp_match({hgvs_p}, 'p\\.\\(?[A-Z][a-z]{{0,2}}(\\d+)'))[1]::int"


def get_protein_domain_classification_sql(hgvs_p: str = "vf.hgvs_p") -> str:
    """Generate a CASE expression bucketing missense variants by domain.

    Classifies missense variants into HNF1B protein domains based on
    the amino-acid position extracted from HGVS.p notation:

    - **POU-S**: aa 90-173 (DNA binding domain 1)
    - **POU-H**: aa 232-305 (DNA binding domain 2)
    - **TAD**:   aa 314-557 (Transactivation domain)
    - **Other**: outside defined domains, or position extraction failed

    Args:
        hgvs_p: SQL expression holding the protein notation.
    """
    pos_sql = get_amino_acid_position_sql(hgvs_p)
    pou_s = HNF1B_PROTEIN_DOMAINS["POU-S"]
    pou_h = HNF1B_PROTEIN_DOMAINS["POU-H"]
    tad = HNF1B_PROTEIN_DOMAINS["TAD"]

    return f"""CASE
    WHEN {pos_sql} BETWEEN {pou_s["start"]} AND {pou_s["end"]} THEN 'POU-S'
    WHEN {pos_sql} BETWEEN {pou_h["start"]} AND {pou_h["end"]} THEN 'POU-H'
    WHEN {pos_sql} BETWEEN {tad["start"]} AND {tad["end"]} THEN 'TAD'
    ELSE 'Other'
END"""


def get_vcf_id_extraction_sql(
    vd_path: str = "gi->'variantInterpretation'->'variationDescriptor'",
) -> str:
    """Generate SQL extracting a normalised VCF id for the annotations JOIN.

    Pulls the first VCF expression value from a variationDescriptor
    and normalises it to the format stored in ``variant_annotations``:

    - strip ``chr`` prefix (case-insensitive)
    - convert ``:`` separators to ``-``
    - uppercase

    GRCh37 expressions (written by the curation form next to the GRCh38 one) are
    skipped: annotations are keyed on GRCh38.
    """
    return f"""UPPER(
        REGEXP_REPLACE(
            REGEXP_REPLACE(
                (SELECT expr->>'value'
                 FROM jsonb_array_elements({vd_path}->'expressions') expr
                 WHERE expr->>'syntax' = 'vcf'
                   AND expr->>'version' IS DISTINCT FROM 'GRCh37'
                 LIMIT 1),
                '^chr', '', 'i'
            ),
            ':',
            '-',
            'g'
        )
    )"""
