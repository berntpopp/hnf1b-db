"""Survival handler comparing variant types (CNV vs Truncating vs Non-truncating)."""

from typing import Dict, List

from ...sql_fragments import variant_class_sql
from .base import SurvivalHandler


class VariantTypeHandler(SurvivalHandler):
    """Handler for variant type comparison (CNV vs Truncating vs Non-truncating)."""

    @property
    def comparison_type(self) -> str:
        return "variant_type"

    @property
    def group_names(self) -> List[str]:
        return ["CNV", "Truncating", "Non-truncating"]

    @property
    def group_definitions(self) -> Dict[str, str]:
        return {
            "CNV": (
                "Copy number variants: deletions or duplications ≥50kb "
                "(17q12 deletion/duplication syndrome)"
            ),
            "Truncating": (
                "Frameshift, nonsense (stop gained), splice site and start-loss "
                "variants, or intragenic deletions/duplications <50kb"
            ),
            "Non-truncating": (
                "Missense, in-frame, synonymous, stop-loss, UTR and deep intronic "
                "variants"
            ),
        }

    def group_sql(self) -> str:
        return variant_class_sql("vf")

    def _get_inclusion_exclusion_criteria(self) -> Dict[str, str]:
        return {
            "inclusion_criteria": (
                "Pathogenic (P) and Likely Pathogenic (LP) variants only. "
                "Requires CKD assessment data."
            ),
            "exclusion_criteria": "VUS, Likely Benign, and Benign variants excluded",
        }
