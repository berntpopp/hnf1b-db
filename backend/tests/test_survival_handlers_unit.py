"""Unit tests for the row processing in the survival handlers.

The SQL is covered on real cohorts in ``test_survival_cohorts.py``. Here fake rows
(``types.SimpleNamespace``) drive ``SurvivalHandler._collect_observations`` and
``_build_result`` directly, so their edge cases need no database.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.phenopackets.routers.aggregations.survival.handlers import (
    DiseaseSubtypeHandler,
    PathogenicityHandler,
    ProteinDomainHandler,
    SurvivalHandlerFactory,
    VariantTypeHandler,
)


def _row(group="CNV", age="P40Y", event=False, onsets=()) -> Any:
    return SimpleNamespace(
        group_name=group, current_age=age, has_event=event, onset_ages=list(onsets)
    )


class TestCollectObservations:
    """One row per person becomes at most one observation."""

    def _collect(self, *rows, at_last_encounter=False):
        return VariantTypeHandler()._collect_observations(
            rows, at_last_encounter=at_last_encounter
        )

    def test_events_use_the_earliest_parseable_onset(self) -> None:
        """Unparseable onsets are ignored when another one is known."""
        groups, excluded = self._collect(
            _row(event=True, onsets=["P30Y", None, "unknown", "P20Y6M"]),
            _row("Truncating"),
        )
        assert groups == {
            "CNV": [(20.5, True)],
            "Truncating": [(40.0, False)],
            "Non-truncating": [],
        }
        assert not any(sum(counts.values()) for counts in excluded.values())

    def test_onset_at_birth_is_an_event_at_zero(self) -> None:
        """Zero is an age, not a missing value."""
        groups, _ = self._collect(_row(event=True, onsets=["P0D"]))
        assert groups["CNV"] == [(0.0, True)]

    def test_people_without_a_time_are_counted_as_excluded(self) -> None:
        """An event without onset and a control without age are told apart."""
        groups, excluded = self._collect(
            _row(event=True, onsets=[None]),
            _row(event=True),
            _row(age=None),
            _row(age="not-an-age"),
        )
        assert groups["CNV"] == []
        assert excluded["CNV"] == {
            "excluded_unknown_onset": 2,
            "excluded_unknown_age": 2,
        }

    def test_last_encounter_ignores_onsets(self) -> None:
        """The current_age endpoint times everybody at the last encounter."""
        groups, excluded = self._collect(
            _row(event=True, onsets=["P10Y"]),
            _row(event=False),
            _row(event=True, age=None, onsets=["P10Y"]),
            at_last_encounter=True,
        )
        assert groups["CNV"] == [(40.0, True), (40.0, False)]
        assert excluded["CNV"]["excluded_unknown_age"] == 1

    def test_unknown_groups_are_ignored(self) -> None:
        """A precedence-only group (CNV in the pathogenicity comparison) drops out."""
        groups, _ = PathogenicityHandler()._collect_observations(
            [_row("CNV"), _row("VUS")], at_last_encounter=False
        )
        assert groups == {"P/LP": [], "VUS": [(40.0, False)]}


class TestBuildResultCalculations:
    """Curves and pairwise tests in ``_build_result``."""

    def _build(self, handler, **groups):
        named = {name: groups.get(name, []) for name in handler.group_names}
        excluded = {
            name: {"excluded_unknown_onset": 1, "excluded_unknown_age": 0}
            for name in handler.group_names
        }
        return handler._build_result("Any CKD", named, {"k": "v"}, excluded)

    def test_every_pair_of_non_empty_groups_is_tested(self) -> None:
        """Three groups give three tests; empty groups give none."""
        result = self._build(
            VariantTypeHandler(),
            **{
                "CNV": [(20.0, True), (30.0, False)],
                "Truncating": [(25.0, True), (35.0, True)],
                "Non-truncating": [(40.0, False), (45.0, True)],
            },
        )
        assert result["comparison_type"] == "variant_type"
        assert len(result["statistical_tests"]) == 3

    def test_empty_groups_are_reported_in_metadata_only(self) -> None:
        """A group without observations has no curve but keeps its counts."""
        result = self._build(VariantTypeHandler(), CNV=[(20.0, True)])
        assert [g["name"] for g in result["groups"]] == ["CNV"]
        assert result["groups"][0]["excluded_unknown_onset"] == 1
        assert result["statistical_tests"] == []
        assert result["metadata"]["k"] == "v"
        assert (
            result["metadata"]["excluded_by_group"]["Truncating"][
                "excluded_unknown_onset"
            ]
            == 1
        )


# --------------------------------------------------------------------------
# SurvivalHandlerFactory — dispatch + error handling
# --------------------------------------------------------------------------


class TestSurvivalHandlerFactoryDispatch:
    """The factory maps comparison-type strings to handler classes."""

    @pytest.mark.parametrize(
        "comparison_type,expected_class",
        [
            ("variant_type", VariantTypeHandler),
            ("pathogenicity", PathogenicityHandler),
            ("disease_subtype", DiseaseSubtypeHandler),
            ("protein_domain", ProteinDomainHandler),
        ],
    )
    def test_factory_returns_expected_handler(
        self, comparison_type: str, expected_class: type
    ) -> None:
        """Every registered comparison type returns a fresh handler instance."""
        handler = SurvivalHandlerFactory.get_handler(comparison_type)
        assert isinstance(handler, expected_class)
        assert handler.comparison_type == comparison_type

    def test_factory_raises_value_error_for_unknown_type(self) -> None:
        """Unknown comparison types raise ``ValueError`` — this is what
        the endpoint then catches and converts to ``HTTPException(400)``.
        """
        with pytest.raises(ValueError, match="Unknown comparison type"):
            SurvivalHandlerFactory.get_handler("not_a_real_type")

    def test_factory_get_valid_comparison_types_lists_all_four(self) -> None:
        """The factory exposes a list of supported comparison types."""
        types = SurvivalHandlerFactory.get_valid_comparison_types()
        assert set(types) == {
            "variant_type",
            "pathogenicity",
            "disease_subtype",
            "protein_domain",
        }


class TestQueries:
    """Properties every comparison must have in its SQL."""

    @pytest.mark.parametrize(
        "handler",
        [
            VariantTypeHandler(),
            PathogenicityHandler(),
            DiseaseSubtypeHandler(),
            ProteinDomainHandler(),
        ],
        ids=lambda handler: handler.comparison_type,
    )
    def test_shared_rules(self, handler) -> None:
        """Published head revisions, both verdict fields, no inlined HPO terms."""
        query = handler.build_query()
        assert "head_published_revision_id" in query
        assert "r.content_jsonb" in query
        assert "e2e-" in query
        assert "acmgPathogenicityClassification" in query
        assert "GROUP BY phenopacket_id" in query
        assert "HP:" not in query
