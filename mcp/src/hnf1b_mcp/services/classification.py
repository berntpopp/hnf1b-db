"""The one rule for what counts as a pathogenicity classification."""

from __future__ import annotations

from typing import Any

from ..contract import VARIANT_CLASSIFICATION_VALUES


def acmg_class(*candidates: Any) -> str | None:
    """Return the first candidate that is one of the five ACMG classes.

    Records also hold values such as ``NOT_PROVIDED`` or ``CAUSATIVE``. Those say
    nothing about the ACMG class, so they must not be shown as one.

    Args:
        *candidates: Stored values in order of precedence.

    Returns:
        The class, or ``None`` when no candidate is one.
    """
    return next((c for c in candidates if c in VARIANT_CLASSIFICATION_VALUES), None)
