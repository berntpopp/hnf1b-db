"""JSONB path constants and value expressions for phenopacket aggregation queries.

These sit at the bottom of the import graph and define, once, how the aggregation
endpoints read a classification, an age and a phenotype assessment out of a
published document.
"""

# Base path to variationDescriptor within genomicInterpretation.
VD_BASE = "diagnosis,genomicInterpretations,0,variantInterpretation,variationDescriptor"

# Variation descriptor field paths (require interp alias in query).
# Note: triple braces ``{{{`` produce literal ``{`` + f-string substitution.
VD_ID = f"interp.value#>>'{{{VD_BASE},id}}'"
VD_EXTENSIONS = f"interp.value#>'{{{VD_BASE},extensions}}'"
VD_EXPRESSIONS = f"interp.value#>'{{{VD_BASE},expressions}}'"

# Path from an unnested genomicInterpretation (alias ``gi``) to its descriptor.
GI_VARIATION_DESCRIPTOR = "gi->'variantInterpretation'->'variationDescriptor'"

# Interpretation status path (used for P/LP filtering).
INTERP_STATUS_PATH = (
    "COALESCE("
    "interp.value->'diagnosis'->'genomicInterpretations'->0"
    "->'variantInterpretation'->>'acmgPathogenicityClassification', "
    "interp.value->'diagnosis'->'genomicInterpretations'->0->>'interpretationStatus'"
    ")"
)

# ACMG classes, most severe first. When reports disagree about one variant, the
# most severe class is shown and the disagreement is flagged separately.
CLASSIFICATION_SEVERITY = (
    "PATHOGENIC",
    "LIKELY_PATHOGENIC",
    "UNCERTAIN_SIGNIFICANCE",
    "LIKELY_BENIGN",
    "BENIGN",
)
_SEVERITY_ARRAY = f"ARRAY{list(CLASSIFICATION_SEVERITY)}"


def pathogenicity_sql(gi: str = "gi") -> str:
    """Return the classification of one unnested genomicInterpretation.

    Documents imported from the spreadsheet keep the verdict in
    ``interpretationStatus``; the typed curation projection keeps it in
    ``acmgPathogenicityClassification`` and uses ``interpretationStatus`` for the
    GA4GH contribution (e.g. ``CAUSATIVE``). Every reader must accept both.

    Args:
        gi: SQL expression or alias of the genomicInterpretation element.
    """
    return (
        f"COALESCE({gi}->'variantInterpretation'->>'acmgPathogenicityClassification', "
        f"{gi}->>'interpretationStatus')"
    )


def is_pathogenic_sql(gi: str = "gi") -> str:
    """Return a predicate selecting P/LP genomicInterpretations."""
    return f"{pathogenicity_sql(gi)} IN ('PATHOGENIC', 'LIKELY_PATHOGENIC')"


def most_severe_classification_sql(column: str) -> str:
    """Return an aggregate picking the most severe class in a group.

    Args:
        column: Column holding the output of :func:`pathogenicity_sql`.
    """
    return (
        f"(ARRAY_AGG({column} ORDER BY "
        f"array_position({_SEVERITY_ARRAY}, {column}) NULLS LAST, {column}) "
        f"FILTER (WHERE {column} IS NOT NULL))[1]"
    )


def classification_conflict_sql(column: str) -> str:
    """Return an aggregate that is true when a group holds more than one class.

    Args:
        column: Column holding the output of :func:`pathogenicity_sql`.
    """
    return (
        f"(COUNT(DISTINCT {column}) "
        f"FILTER (WHERE {column} = ANY({_SEVERITY_ARRAY})) > 1)"
    )


def iso_age_sql(time_element: str) -> str:
    """Return the ISO 8601 age held by a GA4GH ``TimeElement``-like object.

    Three shapes are stored: flat ``iso8601duration`` and a plain string in
    ``age`` (spreadsheet importer), and nested ``age.iso8601duration`` (curation UI
    and typed projection).

    Args:
        time_element: SQL expression for the JSONB object, e.g. ``pf->'onset'``.
    """
    return (
        f"COALESCE({time_element}->>'iso8601duration', "
        f"{time_element}->'age'->>'iso8601duration', "
        f"CASE WHEN jsonb_typeof({time_element}->'age') = 'string' "
        f"THEN {time_element}->>'age' END)"
    )


# Subject age at the last encounter (used in survival queries).
CURRENT_AGE_PATH = iso_age_sql("r.content_jsonb->'subject'->'timeAtLastEncounter'")


def has_feature_sql(terms_bind: str, *, present_only: bool, content: str) -> str:
    """Return a predicate: the document assesses one of the given HPO terms.

    Args:
        terms_bind: Name of the bind parameter holding a list of term ids.
        present_only: Match present features only; otherwise a feature recorded as
            excluded counts too, i.e. the person *was assessed*.
        content: SQL expression for the phenopacket document.
    """
    polarity = (
        " AND NOT COALESCE((pf->>'excluded')::boolean, false)" if present_only else ""
    )
    return (
        "EXISTS (SELECT 1 FROM "
        f"jsonb_array_elements({content}->'phenotypicFeatures') pf "
        f"WHERE pf->'type'->>'id' = ANY(:{terms_bind}){polarity})"
    )
