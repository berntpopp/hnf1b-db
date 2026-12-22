"""Abstract base class and shared query/statistics logic for survival handlers."""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.phenopackets.survival_analysis import (
    apply_bonferroni_correction,
    calculate_kaplan_meier,
    calculate_log_rank_test,
    parse_iso8601_age,
)

from ...sql_fragments import (
    CURRENT_AGE_PATH,
    GI_VARIATION_DESCRIPTOR,
    has_feature_sql,
    is_pathogenic_sql,
    iso_age_sql,
    variant_facts_sql,
)
from ...sql_fragments.ctes import PUBLIC_FILTER_FRAGMENT


class SurvivalHandler(ABC):
    """Abstract base class for survival analysis handlers.

    A concrete handler only says how one variant (or person) maps to a group. The
    base class guarantees what every comparison needs to be valid:

    - one observation per person, at the *earliest* recorded onset;
    - one group per person, chosen by :attr:`group_precedence`;
    - only people whose kidney function was assessed, i.e. with at least one CKD
      term recorded as present or excluded, enter the risk set.
    """

    @property
    @abstractmethod
    def comparison_type(self) -> str:
        """Return the comparison type identifier."""

    @property
    @abstractmethod
    def group_names(self) -> List[str]:
        """Return the list of group names for this comparison."""

    @property
    @abstractmethod
    def group_definitions(self) -> Dict[str, str]:
        """Return descriptions for each group."""

    @abstractmethod
    def group_sql(self) -> str:
        """Return SQL mapping one variant row to a group name.

        Available aliases: ``r`` (head revision), ``gi`` (genomicInterpretation) and
        ``vf`` (:func:`variant_facts_sql`).
        """

    @property
    def group_precedence(self) -> List[str]:
        """Return group names in the order used when a person fits several.

        A name that is not in :attr:`group_names` removes the person from the
        comparison.
        """
        return self.group_names

    def variant_filter_sql(self) -> str:
        """Return the predicate selecting the variants that count (default P/LP)."""
        return is_pathogenic_sql("gi")

    def query_params(self) -> Dict[str, Any]:
        """Return extra bind parameters used by :meth:`group_sql`."""
        return {}

    def build_query(self) -> str:
        """Build the query returning one row per person.

        Columns: ``group_name``, ``current_age``, ``has_event`` and ``onset_ages``
        (every recorded onset of the endpoint, as ISO 8601 strings).
        """
        return f"""
        WITH variants AS (
            SELECT
                p.phenopacket_id,
                r.id AS revision_id,
                {self.group_sql()} AS group_name
            FROM phenopackets p
            JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
            CROSS JOIN LATERAL jsonb_array_elements(r.content_jsonb->'interpretations') AS interp
            CROSS JOIN LATERAL jsonb_array_elements(interp->'diagnosis'->'genomicInterpretations') AS gi
            CROSS JOIN {variant_facts_sql(GI_VARIATION_DESCRIPTOR)} AS vf
            WHERE {PUBLIC_FILTER_FRAGMENT}
                AND {has_feature_sql("ckd_terms", present_only=False, content="r.content_jsonb")}
                AND {self.variant_filter_sql()}
        ),
        people AS (
            SELECT
                phenopacket_id,
                revision_id,
                (ARRAY_AGG(
                    group_name ORDER BY array_position(CAST(:group_precedence AS text[]), group_name)
                ))[1] AS group_name
            FROM variants
            WHERE group_name = ANY(:group_precedence)
            GROUP BY phenopacket_id, revision_id
        )
        SELECT
            people.group_name,
            {CURRENT_AGE_PATH} AS current_age,
            {has_feature_sql("event_terms", present_only=True, content="r.content_jsonb")} AS has_event,
            ARRAY(
                SELECT {iso_age_sql("pf->'onset'")}
                FROM jsonb_array_elements(r.content_jsonb->'phenotypicFeatures') pf
                WHERE pf->'type'->>'id' = ANY(:event_terms)
                    AND NOT COALESCE((pf->>'excluded')::boolean, false)
            ) AS onset_ages
        FROM people
        JOIN phenopacket_revisions r ON r.id = people.revision_id
        ORDER BY people.phenopacket_id
        """

    async def handle(
        self,
        db: AsyncSession,
        endpoint_label: str,
        endpoint_hpo_terms: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Execute survival analysis for this comparison type.

        Args:
            db: Database session
            endpoint_label: Human-readable endpoint description
            endpoint_hpo_terms: HPO terms defining the endpoint (None for current_age)

        Returns:
            Complete survival analysis response
        """
        at_last_encounter = endpoint_hpo_terms is None
        event_terms = (
            settings.hpo_terms.kidney_failure
            if endpoint_hpo_terms is None
            else endpoint_hpo_terms
        )
        result = await db.execute(
            text(self.build_query()),
            {
                "ckd_terms": settings.hpo_terms.ckd_stages,
                "event_terms": event_terms,
                "group_precedence": self.group_precedence,
                **self.query_params(),
            },
        )
        groups, excluded = self._collect_observations(
            result.fetchall(), at_last_encounter=at_last_encounter
        )
        metadata = (
            self._get_current_age_metadata()
            if at_last_encounter
            else self._get_standard_metadata(endpoint_label)
        )
        return self._build_result(endpoint_label, groups, metadata, excluded)

    def _collect_observations(
        self, rows: Sequence[Any], *, at_last_encounter: bool
    ) -> Tuple[Dict[str, List[tuple]], Dict[str, Dict[str, int]]]:
        """Turn one-row-per-person results into ``(age, event)`` observations.

        Args:
            rows: Rows of :meth:`build_query`
            at_last_encounter: Time every person at the last encounter (the
                ``current_age`` endpoint) instead of at the onset of the event

        Returns:
            Observations per group, and per group the number of people who cannot be
            placed on the time axis
        """
        groups: Dict[str, List[tuple]] = {name: [] for name in self.group_names}
        excluded = {
            name: {"excluded_unknown_onset": 0, "excluded_unknown_age": 0}
            for name in self.group_names
        }

        for row in rows:
            if row.group_name not in groups:
                continue
            if row.has_event and not at_last_encounter:
                onsets = [
                    age
                    for age in map(parse_iso8601_age, row.onset_ages)
                    if age is not None
                ]
                if onsets:
                    groups[row.group_name].append((min(onsets), True))
                else:
                    excluded[row.group_name]["excluded_unknown_onset"] += 1
                continue

            current_age = parse_iso8601_age(row.current_age)
            if current_age is None:
                excluded[row.group_name]["excluded_unknown_age"] += 1
            else:
                groups[row.group_name].append((current_age, row.has_event))

        return groups, excluded

    def _build_result(
        self,
        endpoint_label: str,
        groups: Dict[str, List[tuple]],
        metadata: Dict[str, Any],
        excluded: Dict[str, Dict[str, int]],
    ) -> Dict[str, Any]:
        """Build the standard survival analysis response."""
        return {
            "comparison_type": self.comparison_type,
            "endpoint": endpoint_label,
            "groups": [
                {
                    "name": group_name,
                    "n": len(event_times),
                    "events": sum(1 for _, event in event_times if event),
                    **excluded[group_name],
                    "survival_data": calculate_kaplan_meier(event_times),
                }
                for group_name, event_times in groups.items()
                if event_times
            ],
            "statistical_tests": self._calculate_statistical_tests(groups),
            # Also in the metadata because a group whose members are all excluded has
            # no curve and therefore no entry in "groups".
            "metadata": {**metadata, "excluded_by_group": excluded},
        }

    def _calculate_statistical_tests(
        self, groups: Dict[str, List[tuple]]
    ) -> List[Dict[str, Any]]:
        """Calculate pairwise log-rank tests with Bonferroni correction."""
        statistical_tests = []
        group_names = [g for g in groups.keys() if groups[g]]

        for i in range(len(group_names)):
            for j in range(i + 1, len(group_names)):
                group1 = group_names[i]
                group2 = group_names[j]
                test_result = calculate_log_rank_test(groups[group1], groups[group2])
                statistical_tests.append(
                    {"group1": group1, "group2": group2, **test_result}
                )

        return apply_bonferroni_correction(statistical_tests)

    def _get_common_metadata(self) -> Dict[str, Any]:
        """Get metadata shared by every endpoint."""
        return {
            "unit_of_analysis": (
                "One observation per person. A person who fits several groups is "
                f"counted once, in this order: {' > '.join(self.group_precedence)}"
            ),
            "ckd_assessment": (
                "Only people with at least one CKD term recorded as present or "
                "excluded are included"
            ),
            "group_definitions": self.group_definitions,
            **self._get_inclusion_exclusion_criteria(),
        }

    def _get_current_age_metadata(self) -> Dict[str, Any]:
        """Get metadata for current_age endpoint."""
        return {
            "event_definition": (
                f"Kidney failure: CKD Stage 4 ({settings.hpo_terms.ckd_stage_4}) "
                f"or Stage 5/ESRD ({settings.hpo_terms.ckd_stage_5})"
            ),
            "time_axis": "Age at last clinical encounter (timeAtLastEncounter)",
            "censoring": (
                "Patients without kidney failure are "
                "censored at their last reported age"
            ),
            **self._get_common_metadata(),
        }

    def _get_standard_metadata(self, endpoint_label: str) -> Dict[str, Any]:
        """Get metadata for standard CKD endpoint."""
        return {
            "event_definition": f"First recorded {endpoint_label}",
            # The source reports often give the age at the examination that found
            # the stage, not the age at which it began.
            "time_axis": (
                "Age at onset or at report (earliest phenotypicFeatures.onset)"
            ),
            "censoring": (
                "Patients without the endpoint are censored at their last reported "
                "age. Patients with the endpoint but no recorded age for it are left "
                "out and counted in excluded_unknown_onset"
            ),
            **self._get_common_metadata(),
        }

    @abstractmethod
    def _get_inclusion_exclusion_criteria(self) -> Dict[str, str]:
        """Return inclusion/exclusion criteria specific to this comparison."""
