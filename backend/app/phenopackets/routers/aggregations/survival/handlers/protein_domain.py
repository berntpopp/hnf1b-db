"""Survival handler comparing missense variants by HNF1B protein domain."""

from typing import Any, Dict, List

from ...sql_fragments import (
    HNF1B_PROTEIN_DOMAINS,
    get_protein_domain_classification_sql,
    is_missense_sql,
    is_pathogenic_sql,
)
from .base import SurvivalHandler


class ProteinDomainHandler(SurvivalHandler):
    """Handler for protein domain comparison (POU-S vs POU-H vs TAD vs Other).

    Stratifies missense variants by their location within HNF1B functional
    domains based on amino acid position extracted from HGVS.p notation.

    Note: Only includes missense variants with valid HGVS.p notation.
    CNVs, deletions, and truncating variants are excluded.
    """

    @property
    def comparison_type(self) -> str:
        return "protein_domain"

    @property
    def group_names(self) -> List[str]:
        return ["POU-S", "POU-H", "TAD", "Other"]

    @property
    def group_definitions(self) -> Dict[str, str]:
        return {
            "POU-S": (
                f"POU-specific domain (aa {HNF1B_PROTEIN_DOMAINS['POU-S']['start']}-"
                f"{HNF1B_PROTEIN_DOMAINS['POU-S']['end']}): DNA binding domain 1"
            ),
            "POU-H": (
                f"POU-homeodomain (aa {HNF1B_PROTEIN_DOMAINS['POU-H']['start']}-"
                f"{HNF1B_PROTEIN_DOMAINS['POU-H']['end']}): DNA binding domain 2"
            ),
            "TAD": (
                f"Transactivation domain (aa {HNF1B_PROTEIN_DOMAINS['TAD']['start']}-"
                f"{HNF1B_PROTEIN_DOMAINS['TAD']['end']}): Coactivator recruitment"
            ),
            "Other": "Variants outside defined domains or with unclassified position",
        }

    def variant_filter_sql(self) -> str:
        return f"{is_pathogenic_sql('gi')} AND {is_missense_sql('vf')}"

    def group_sql(self) -> str:
        return get_protein_domain_classification_sql("vf.hgvs_p")

    def _get_inclusion_exclusion_criteria(self) -> Dict[str, str]:
        return {
            "inclusion_criteria": (
                "Missense variants with valid HGVS.p notation only. "
                "Pathogenic (P) and Likely Pathogenic (LP) classification. "
                "Requires CKD assessment data."
            ),
            "exclusion_criteria": (
                "CNVs and large deletions excluded (no amino acid position). "
                "Truncating variants excluded (frameshift, nonsense, splice). "
                "VUS, Likely Benign, and Benign variants excluded."
            ),
        }

    def _get_common_metadata(self) -> Dict[str, Any]:
        """Add the domain boundaries and their sources."""
        return {
            **super()._get_common_metadata(),
            "domain_boundaries": {
                name: {"start": domain["start"], "end": domain["end"]}
                for name, domain in HNF1B_PROTEIN_DOMAINS.items()
            },
            "references": ["UniProt P35680", "doi:10.3390/ijms251910609"],
        }
