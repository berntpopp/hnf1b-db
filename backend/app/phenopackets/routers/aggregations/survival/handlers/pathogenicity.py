"""Survival handler comparing pathogenicity classifications (P/LP vs VUS)."""

from typing import Dict, List

from ...sql_fragments import is_pathogenic_sql, pathogenicity_sql
from .base import SurvivalHandler


class PathogenicityHandler(SurvivalHandler):
    """Handler for pathogenicity comparison (P/LP vs VUS)."""

    @property
    def comparison_type(self) -> str:
        return "pathogenicity"

    @property
    def group_names(self) -> List[str]:
        return ["P/LP", "VUS"]

    @property
    def group_definitions(self) -> Dict[str, str]:
        return {
            "P/LP": "P/LP variants per ACMG/AMP guidelines",
            "VUS": (
                "Variants of Uncertain Significance - insufficient evidence "
                "to classify as pathogenic or benign"
            ),
        }

    @property
    def group_precedence(self) -> List[str]:
        # A CNV carrier leaves the comparison altogether: a second, uncertain variant
        # must not put someone with a 17q12 deletion on the VUS curve.
        return ["CNV", *self.group_names]

    def variant_filter_sql(self) -> str:
        return "TRUE"

    def group_sql(self) -> str:
        return f"""CASE
            WHEN vf.sv_type IS NOT NULL THEN 'CNV'
            WHEN {is_pathogenic_sql("gi")} THEN 'P/LP'
            WHEN {pathogenicity_sql("gi")} = 'UNCERTAIN_SIGNIFICANCE' THEN 'VUS'
        END"""

    def _get_inclusion_exclusion_criteria(self) -> Dict[str, str]:
        return {
            "inclusion_criteria": "P/LP and VUS variants only. Requires CKD data.",
            "exclusion_criteria": (
                "CNV carriers excluded (lack standard ACMG classification). "
                "Likely Benign and Benign variants excluded."
            ),
        }
