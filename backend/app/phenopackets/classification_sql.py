"""How SQL reads the ACMG class out of a phenopacket, defined once.

Search and the aggregation endpoints share it, so a filter, a facet and a chart
cannot disagree about a variant's class.
"""

# ACMG classes, most severe first. When reports disagree about one variant, the
# most severe class is shown and the disagreement is flagged separately.
CLASSIFICATION_SEVERITY = (
    "PATHOGENIC",
    "LIKELY_PATHOGENIC",
    "UNCERTAIN_SIGNIFICANCE",
    "LIKELY_BENIGN",
    "BENIGN",
)
SEVERITY_ARRAY = f"ARRAY{list(CLASSIFICATION_SEVERITY)}"


def pathogenicity_sql(gi: str = "gi") -> str:
    """Return the classification of one unnested genomicInterpretation.

    Documents imported from the spreadsheet keep the verdict in
    ``interpretationStatus``; the typed curation projection keeps it in
    ``acmgPathogenicityClassification`` and uses ``interpretationStatus`` for the
    GA4GH contribution (e.g. ``CAUSATIVE``), writing ``NOT_PROVIDED`` as the class
    when none was stated. Only the five ACMG classes count, so neither a
    contribution nor a placeholder is ever reported as a class.

    Args:
        gi: SQL expression or alias of the genomicInterpretation element.

    Returns:
        SQL yielding an ACMG class, or NULL when the document states none.
    """
    stated = f"{gi}->'variantInterpretation'->>'acmgPathogenicityClassification'"
    legacy = f"{gi}->>'interpretationStatus'"
    return (
        f"(CASE WHEN {stated} = ANY({SEVERITY_ARRAY}) THEN {stated} "
        f"WHEN {legacy} = ANY({SEVERITY_ARRAY}) THEN {legacy} END)"
    )
