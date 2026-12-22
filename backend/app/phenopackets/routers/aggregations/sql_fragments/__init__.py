"""Aggregation SQL fragments sub-package.

Split from the old 748-LOC flat ``sql_fragments.py`` during Wave 4.
The public import path is unchanged::

    from app.phenopackets.routers.aggregations.sql_fragments import (
        UNIQUE_VARIANTS_CTE,
        get_unique_variants_query,
        HNF1B_PROTEIN_DOMAINS,
        # ... etc.
    )

Submodules:

- ``paths``          — JSONB paths; pathogenicity, age and assessment expressions
- ``classification`` — the CNV / Truncating / Non-truncating classifier and the
  variant-type CASE expressions
- ``ctes``           — common table expressions (``UNIQUE_VARIANTS_CTE``, ...)
- ``protein_domain`` — HNF1B protein-domain classification helpers
"""

from .classification import (
    CNV_MIN_LENGTH_BP,
    STRUCTURAL_TYPE_CASE,
    VALID_STRUCTURAL_TYPES,
    VARIANT_TYPE_CASE,
    get_structural_type_filter,
    is_missense_sql,
    structural_length_sql,
    variant_class_sql,
    variant_facts_sql,
)
from .ctes import (
    PUBLIC_FILTER_FRAGMENT,
    UNIQUE_VARIANTS_CTE,
    VCF_VARIANT_PATTERNS,
    VCF_VARIANTS_CTE,
    get_pending_variants_count_query,
    get_pending_variants_query,
    get_unique_variants_query,
    get_variant_sync_status_query,
)
from .paths import (
    CLASSIFICATION_SEVERITY,
    CURRENT_AGE_PATH,
    GI_VARIATION_DESCRIPTOR,
    INTERP_STATUS_PATH,
    VD_BASE,
    VD_EXPRESSIONS,
    VD_EXTENSIONS,
    VD_ID,
    classification_conflict_sql,
    has_feature_sql,
    is_pathogenic_sql,
    iso_age_sql,
    most_severe_classification_sql,
    pathogenicity_sql,
)
from .protein_domain import (
    HNF1B_PROTEIN_DOMAINS,
    get_amino_acid_position_sql,
    get_protein_domain_classification_sql,
    get_vcf_id_extraction_sql,
)

__all__ = [
    # Paths
    "VD_BASE",
    "VD_ID",
    "VD_EXTENSIONS",
    "VD_EXPRESSIONS",
    "CURRENT_AGE_PATH",
    "GI_VARIATION_DESCRIPTOR",
    "INTERP_STATUS_PATH",
    "CLASSIFICATION_SEVERITY",
    "classification_conflict_sql",
    "has_feature_sql",
    "is_pathogenic_sql",
    "iso_age_sql",
    "most_severe_classification_sql",
    "pathogenicity_sql",
    # Classification
    "VARIANT_TYPE_CASE",
    "STRUCTURAL_TYPE_CASE",
    "VALID_STRUCTURAL_TYPES",
    "get_structural_type_filter",
    "is_missense_sql",
    "structural_length_sql",
    "variant_class_sql",
    "variant_facts_sql",
    "CNV_MIN_LENGTH_BP",
    # CTEs
    "PUBLIC_FILTER_FRAGMENT",
    "VCF_VARIANT_PATTERNS",
    "VCF_VARIANTS_CTE",
    "UNIQUE_VARIANTS_CTE",
    "get_unique_variants_query",
    "get_pending_variants_query",
    "get_pending_variants_count_query",
    "get_variant_sync_status_query",
    # Protein domain
    "HNF1B_PROTEIN_DOMAINS",
    "get_amino_acid_position_sql",
    "get_protein_domain_classification_sql",
    "get_vcf_id_extraction_sql",
]
