"""Survival handler comparing disease subtypes (CAKUT vs MODY vs both vs other)."""

from typing import Any, Dict, List

from app.core.config import settings

from ...sql_fragments import has_feature_sql
from .base import SurvivalHandler


class DiseaseSubtypeHandler(SurvivalHandler):
    """Handler for disease subtype comparison (CAKUT vs CAKUT/MODY vs MODY vs Other)."""

    @property
    def comparison_type(self) -> str:
        return "disease_subtype"

    @property
    def group_names(self) -> List[str]:
        return ["CAKUT", "CAKUT/MODY", "MODY", "Other"]

    @property
    def group_definitions(self) -> Dict[str, str]:
        return {
            "CAKUT": "Congenital anomalies of kidney/urinary tract without diabetes",
            "CAKUT/MODY": "Both CAKUT and MODY phenotypes present",
            "MODY": "Maturity-onset diabetes of the young without CAKUT",
            "Other": "Other HNF1B-related phenotypes without CAKUT or MODY",
        }

    def group_sql(self) -> str:
        cakut = has_feature_sql(
            "cakut_terms", present_only=True, content="r.content_jsonb"
        )
        mody = has_feature_sql(
            "mody_terms", present_only=True, content="r.content_jsonb"
        )
        return f"""CASE
            WHEN {cakut} AND {mody} THEN 'CAKUT/MODY'
            WHEN {cakut} THEN 'CAKUT'
            WHEN {mody} THEN 'MODY'
            ELSE 'Other'
        END"""

    def query_params(self) -> Dict[str, Any]:
        """Return the HPO terms that define the subtypes."""
        return {
            "cakut_terms": [*settings.hpo_terms.cakut, settings.hpo_terms.genital],
            "mody_terms": [settings.hpo_terms.mody],
        }

    def _get_inclusion_exclusion_criteria(self) -> Dict[str, str]:
        return {
            "inclusion_criteria": (
                "Pathogenic (P) and Likely Pathogenic (LP) variants only. "
                "Groups based on phenotype presentation. "
                "Requires CKD assessment data."
            ),
            "exclusion_criteria": (
                "VUS, Likely Benign, and Benign variants excluded. "
                "Classification based on HPO terms present in phenotypicFeatures."
            ),
        }
