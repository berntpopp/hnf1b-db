"""Strict source age parsing regression tests."""

import pytest

from migration.phenopackets.strict_age_parser import AgeParseError, parse_source_age


@pytest.mark.parametrize("raw", ["28w", "35wks", "12 weeks"])
def test_week_tokens_are_gestational_ages(raw):
    parsed = parse_source_age(raw, context="prenatal")
    assert parsed.kind == "gestationalAge"
    assert parsed.iso8601_duration == "P" + raw.split("w")[0].strip() + "W"


def test_week_tokens_require_prenatal_or_fetal_context():
    with pytest.raises(AgeParseError):
        parse_source_age("12 weeks", context="adult")


def test_prenatal_maps_to_antenatal_onset_and_postnatal_stays_unprojected():
    assert parse_source_age("prenatal").term.id == "HP:0030674"
    assert parse_source_age("postnatal").kind == "unprojected"


@pytest.mark.parametrize("raw", ["28", "ten", "3fortnights"])
def test_ambiguous_or_unknown_age_units_fail_closed(raw):
    with pytest.raises(AgeParseError):
        parse_source_age(raw)


@pytest.mark.parametrize(
    ("raw", "duration"),
    [
        ("1y9m", "P1Y9M"),
        ("1y 9m", "P1Y9M"),
        ("1 year, 9 months", "P1Y9M"),
        ("2yrs 3mo 4 days", "P2Y3M4D"),
        ("P1Y9M", "P1Y9M"),
        ("12 years", "P12Y"),
        ("0d", "P0D"),
    ],
)
def test_compound_and_iso_ages_keep_every_stated_unit(raw, duration):
    """The curation sheet writes ages such as ``1y9m``; both parts must survive."""
    parsed = parse_source_age(raw)
    assert parsed.kind == "age"
    assert parsed.iso8601_duration == duration


def test_compound_gestational_age_keeps_weeks_and_days():
    parsed = parse_source_age("28w3d", context="fetus")
    assert parsed.kind == "gestationalAge"
    assert parsed.iso8601_duration == "P28W3D"


def test_antenatal_is_the_same_onset_as_prenatal():
    assert parse_source_age("Antenatal") == parse_source_age("prenatal")


@pytest.mark.parametrize("raw", ["", "P", "1.5y", "9m1y", "1y2y", "1y3w", "1y 9"])
def test_incomplete_or_misordered_compound_ages_fail_closed(raw):
    with pytest.raises(AgeParseError):
        parse_source_age(raw, context="fetus")
