"""Molecular consequence computation from HGVS notation and VEP annotations.

This module provides functions to derive molecular consequences (Frameshift, Nonsense,
Missense, etc.) from VEP annotations (primary) or HGVS protein and transcript notations
(fallback).
"""

import re
from typing import Optional

# HGVS patterns shared with the SQL classifier in
# ``routers/aggregations/sql_fragments/classification.py``, so a variant cannot be
# labelled one way in the table and grouped another way in the statistics.
#
# They are applied to normalised notation (``c....`` / ``p....`` with the accession
# and parentheses removed) and use only syntax that Python ``re`` and PostgreSQL
# AREs interpret identically. Avoid ``:word`` inside them: SQLAlchemy ``text()``
# would read it as a bind parameter.
#
# Intronic offsets always follow a digit (``c.544+1``). A bare sign after ``c.`` or
# ``_`` is a 5'UTR position (``c.-150``) and must not be read as a splice site.
HGVS_C_SPLICE_DONOR = r"\d\+[1-6](?!\d)"
HGVS_C_SPLICE_ACCEPTOR = r"\d-[1-3](?!\d)"
# A range with one exonic and one intronic end always removes the splice site. The
# intronic end may be unknown (``c.345-?_400del``).
HGVS_C_CROSSES_EXON_BOUNDARY = (
    r"^c\.\d+[+-][\d?]+_\*?\d+([^\d+-]|$)|^c\.\d+_\d+[+-][\d?]"
)
# Both ends intronic: (exonic base, sign, exonic base, sign). Whether an exon lies in
# between needs arithmetic, see spans_exon().
HGVS_C_INTRONIC_RANGE = r"^c\.(\d{1,9})([+-])[\d?]+_(\d{1,9})([+-])[\d?]+"
HGVS_C_INTRONIC = r"\d[+-]\d"
HGVS_C_5_PRIME_UTR = r"^c\.-\d"
HGVS_C_3_PRIME_UTR = r"^c\.\*"
# A substitution in c.1-3, or a deletion/inversion that starts in the start codon or
# starts before it and ends behind it.
HGVS_C_START_LOST = (
    r"^c\.([123][ACGT]>"
    r"|([123](_\*?\d+([+-][\d?]+)?)?|-\d+([+-][\d?]+)?_\*?\d+([+-][\d?]+)?)(del|inv))"
)
# Coding sequence of NM_000458.4: 557 codons and the stop codon.
CDS_LENGTH_BP = 1674
# The whole coding sequence is lost or doubled, also in the form used for unknown
# breakpoints, ``c.(?_-1)_(*1_?)del``. The event is the sixth group.
HGVS_C_WHOLE_CDS = (
    r"^c\.(\?_)?(1|-\d+([+-][\d?]+)?)_" + rf"({CDS_LENGTH_BP}|\*\d+)(_\?)?(del|dup)$"
)
HGVS_C_STOP_LOST = r"^c\.\d+_\*\d+(del|inv)"

HGVS_P_SYNONYMOUS = r"=|^p\.([A-Z][a-z]{0,2})\d+\1$"
# "p.0" (no protein produced) is the other way to report a lost start codon.
HGVS_P_START_LOST = r"^p\.(Met|M)1(\D|$)|^p\.0"
HGVS_P_STOP_LOST = r"^p\.(Ter|\*|X)\d|ext"
HGVS_P_FRAMESHIFT = r"fs"
HGVS_P_NONSENSE = r"[Tt]er|\*|X$"
HGVS_P_MISSENSE = r"^p\.([A-Z][a-z]{2}\d+[A-Z][a-z]{2}|[A-Z]\d+[A-Z])$"
HGVS_P_IN_FRAME_INDEL = r"del|ins|dup"

# VEP consequence to display name mapping
# Maps Sequence Ontology terms to human-readable labels
VEP_CONSEQUENCE_MAP = {
    # High impact
    "stop_gained": "Nonsense",
    "frameshift_variant": "Frameshift",
    "stop_lost": "Stop Lost",
    "start_lost": "Start Lost",
    "splice_acceptor_variant": "Splice Acceptor",
    "splice_donor_variant": "Splice Donor",
    # Moderate impact
    "missense_variant": "Missense",
    "inframe_deletion": "In-frame Deletion",
    "inframe_insertion": "In-frame Insertion",
    "splice_region_variant": "Splice Region",
    "splice_donor_5th_base_variant": "Splice Donor (5th base)",
    # Low impact
    "synonymous_variant": "Synonymous",
    "intron_variant": "Intronic Variant",
    "5_prime_UTR_variant": "5' UTR Variant",
    "3_prime_UTR_variant": "3' UTR Variant",
    # Structural
    "copy_number_loss": "Copy Number Loss",
    "copy_number_gain": "Copy Number Gain",
}


def extract_vep_consequence(vep_extensions: Optional[list]) -> Optional[str]:
    """Extract VEP most_severe_consequence from phenopacket extensions.

    Args:
        vep_extensions: List of extension objects from variationDescriptor

    Returns:
        Most severe consequence from VEP or None
    """
    if not vep_extensions:
        return None

    for ext in vep_extensions:
        if ext.get("name") == "vep_annotation":
            vep_data = ext.get("value", {})
            vep_consequence = vep_data.get("most_severe_consequence")
            if vep_consequence:
                # Map VEP term to display name
                return VEP_CONSEQUENCE_MAP.get(
                    vep_consequence, vep_consequence.replace("_", " ").title()
                )

    return None


def _normalise_hgvs(notation: Optional[str], kind: str) -> Optional[str]:
    """Strip the accession and parentheses from an HGVS string.

    Args:
        notation: Full or bare notation, e.g. ``"NP_000449.1:p.(Arg177Ter)"``
        kind: ``"c"`` or ``"p"``

    Returns:
        Bare notation such as ``"p.Arg177Ter"``, or None when *notation* is empty
    """
    if not notation:
        return None
    match = re.search(rf"{kind}\.\S*", notation)
    bare = match.group(0) if match else notation
    return bare.replace("(", "").replace(")", "")


def spans_exon(c_notation: str) -> bool:
    """Return whether a range between two introns contains at least one exon.

    ``c.545-20_809+30del`` removes exon 3; ``c.544+66_545-50del`` stays inside
    intron 2, whose flanking exonic bases are consecutive. The SQL classifier applies
    the same rule.
    """
    match = re.search(HGVS_C_INTRONIC_RANGE, c_notation)
    if not match:
        return False
    first, last = int(match[1]), int(match[3])
    same_intron = first == last or (
        last == first + 1 and match[2] == "+" and match[4] == "-"
    )
    return not same_intron


def _splice_consequence(c_notation: Optional[str]) -> Optional[str]:
    """Return the splice-site consequence of a bare c. notation, if any."""
    if not c_notation:
        return None
    if re.search(HGVS_C_SPLICE_DONOR, c_notation):
        return "Splice Donor"
    if re.search(HGVS_C_SPLICE_ACCEPTOR, c_notation):
        return "Splice Acceptor"
    if re.search(HGVS_C_CROSSES_EXON_BOUNDARY, c_notation) or spans_exon(c_notation):
        return "Splice Donor" if "+" in c_notation else "Splice Acceptor"
    return None


def compute_molecular_consequence(
    transcript: Optional[str],
    protein: Optional[str],
    variant_type: Optional[str] = None,
    vep_extensions: Optional[list] = None,
) -> Optional[str]:
    """Compute molecular consequence from VEP annotations or HGVS notations.

    Uses VEP annotations as primary source (if available), falling back to
    regex-based parsing of HGVS notations.

    Args:
        transcript: HGVS c. notation (e.g., "NM_000458.4:c.1654-2A>T")
        protein: HGVS p. notation (e.g., "NP_000449.1:p.Arg177Ter")
        variant_type: Structural variant type (deletion, duplication, etc.)
        vep_extensions: List of extension objects from variationDescriptor

    Returns:
        Molecular consequence string or None

    Examples:
        >>> compute_molecular_consequence(None, "NP_xxx:p.Arg177Ter", None)
        "Nonsense"
        >>> compute_molecular_consequence(None, "NP_xxx:p.Arg177fs", None)
        "Frameshift"
        >>> compute_molecular_consequence("NM_xxx:c.544+1G>T", None, None)
        "Splice Donor"
        >>> compute_molecular_consequence(None, None, "deletion")
        "Copy Number Loss"
    """
    # Try VEP annotation first (most accurate)
    if vep_extensions:
        vep_consequence = extract_vep_consequence(vep_extensions)
        if vep_consequence:
            return vep_consequence
    # Protein-level consequences come BEFORE the structural type: a small deletion
    # can be a frameshift, not just "Copy Number Loss".
    p_notation = _normalise_hgvs(protein, "p")
    c_notation = _normalise_hgvs(transcript, "c")

    if p_notation:
        # Order matters: "p.Arg165Arg" looks like a missense, "p.Met1Val" like a
        # missense, "p.Ter558TrpextTer20" like a nonsense, and frameshifts usually
        # contain "Ter".
        if re.search(HGVS_P_SYNONYMOUS, p_notation):
            # "p.(=)" is also written for variants whose effect is on splicing.
            return _splice_consequence(c_notation) or "Synonymous"
        if re.search(HGVS_P_START_LOST, p_notation):
            return "Start Lost"
        if re.search(HGVS_P_STOP_LOST, p_notation):
            return "Stop Lost"
        if re.search(HGVS_P_FRAMESHIFT, p_notation):
            return "Frameshift"
        if re.search(HGVS_P_NONSENSE, p_notation):
            return "Nonsense"
        if re.search(HGVS_P_MISSENSE, p_notation):
            return "Missense"
        if "del" in p_notation:
            return "In-frame Deletion"
        if re.search(HGVS_P_IN_FRAME_INDEL, p_notation):
            return "In-frame Insertion"

    if c_notation:
        whole_gene = re.search(HGVS_C_WHOLE_CDS, c_notation)
        if whole_gene:
            is_loss = whole_gene[6] == "del"
            return "Copy Number Loss" if is_loss else "Copy Number Gain"
        splice = _splice_consequence(c_notation)
        if splice:
            return splice
        # Before the UTR check: a deletion can start in the 5'UTR and take the ATG.
        if re.search(HGVS_C_START_LOST, c_notation):
            return "Start Lost"
        if re.search(HGVS_C_STOP_LOST, c_notation):
            return "Stop Lost"
        if re.search(HGVS_C_INTRONIC, c_notation):
            return "Intronic Variant"
        if re.search(HGVS_C_5_PRIME_UTR, c_notation):
            return "5' UTR Variant"
        if re.search(HGVS_C_3_PRIME_UTR, c_notation):
            return "3' UTR Variant"
        if c_notation.startswith("c."):
            return "Coding Sequence Variant"

    # Check variant type last (only for CNVs without protein consequences)
    # This ensures small deletions/insertions with frameshift are not misclassified
    if variant_type:
        if variant_type.lower() in ("deletion", "del"):
            return "Copy Number Loss"
        if variant_type.lower() in ("duplication", "dup"):
            return "Copy Number Gain"

    # Default: unknown consequence
    return None
