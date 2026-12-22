"""Fail-closed unit-aware parser for source age fields."""

from __future__ import annotations

import re

from app.phenopackets.curation.models import OntologyTerm, TemporalValue


class AgeParseError(ValueError):
    """A source age has no unambiguous, allowed interpretation."""


_UNITS = (
    ("Y", r"y|yrs?|years?"),
    ("M", r"m|mos?|months?"),
    ("W", r"w|wks?|weeks?"),
    ("D", r"d|days?"),
)
# Descending units, each at most once: "1y9m", "1 year, 9 months", "28w3d".
_COMPOUND = re.compile(
    r",?\s*".join(rf"(?:(?P<{key}>\d+)\s*(?:{names}))?" for key, names in _UNITS),
    re.IGNORECASE,
)
_ISO_DURATION = re.compile(
    r"P(?=\d)(?:(?P<Y>\d+)Y)?(?:(?P<M>\d+)M)?(?:(?P<W>\d+)W)?(?:(?P<D>\d+)D)?"
)
_GESTATIONAL_CONTEXTS = {"prenatal", "fetal", "fetus"}


def parse_source_age(raw: str, *, context: str | None = None) -> TemporalValue:
    """Parse only explicit source age syntax; never default a bare number to years.

    Args:
        raw: Source cell, e.g. ``1y 9m``, ``P1Y9M``, ``28w3d`` or ``prenatal``.
        context: Source cohort. Week syntax is a gestational age and is only
            accepted for a prenatal or fetal case.

    Raises:
        AgeParseError: if the cell has no single, unit-qualified reading.
    """
    value = raw.strip()
    lowered = value.casefold()
    if lowered in {"prenatal", "antenatal"}:
        return TemporalValue(
            kind="ontologyClass",
            term=OntologyTerm(id="HP:0030674", label="Antenatal onset"),
        )
    if lowered == "postnatal":
        return TemporalValue(kind="unprojected")
    match = _ISO_DURATION.fullmatch(value) or _COMPOUND.fullmatch(value)
    parts = {
        key: int(amount)
        for key, amount in (match.groupdict().items() if match else ())
        if amount is not None
    }
    if not parts:
        raise AgeParseError("ambiguous or unsupported source age")
    duration = "P" + "".join(f"{parts[key]}{key}" for key, _ in _UNITS if key in parts)
    if "W" not in parts:
        return TemporalValue(kind="age", iso8601_duration=duration)
    if parts.keys() - {"W", "D"}:
        raise AgeParseError("weeks cannot be combined with years or months")
    if (context or "").strip().casefold() not in _GESTATIONAL_CONTEXTS:
        raise AgeParseError("gestational week syntax requires prenatal/fetal context")
    return TemporalValue(kind="gestationalAge", iso8601_duration=duration)
