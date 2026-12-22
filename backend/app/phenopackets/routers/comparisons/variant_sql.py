"""Group definitions for the comparison endpoint.

The rules that sort a *variant* into CNV / Truncating / Non-truncating are shared
with the survival curves (``aggregations/sql_fragments/classification.py``). This
module only says which *people* form the two groups of each comparison, in terms of
the per-person flags computed by :mod:`query`:

- ``has_cnv``                       — carries a deletion/duplication of >= 50 kb
- ``has_cnv_deletion`` / ``has_cnv_duplication`` — the same, by direction
- ``has_truncating``                — carries a truncating variant that is not a CNV

Everybody in the source set carries at least one P/LP variant.
"""

from __future__ import annotations

from typing import Tuple


def build_group_conditions(comparison: str) -> Tuple[str, str, str, str]:
    """Return the group conditions and display names for a comparison mode.

    A person with several variants belongs to one group only. The conditions encode
    the precedence CNV > Truncating > Non-truncating, and deletion > duplication.

    Args:
        comparison: One of

            - ``truncating_vs_non_truncating`` — CNVs count as truncating
            - ``truncating_vs_non_truncating_excl_cnv`` — CNV carriers left out
            - ``cnv_vs_point_mutation`` — CNV carriers vs everybody else
            - ``cnv_deletion_vs_duplication`` — 17q deletions vs duplications

    Returns:
        ``(group1_condition, group2_condition, group1_name, group2_name)``

    Raises:
        ValueError: If the comparison name is not recognised
    """
    if comparison == "truncating_vs_non_truncating":
        return (
            "has_cnv OR has_truncating",
            "NOT (has_cnv OR has_truncating)",
            "Truncating",
            "Non-truncating",
        )
    if comparison == "truncating_vs_non_truncating_excl_cnv":
        return (
            "NOT has_cnv AND has_truncating",
            "NOT has_cnv AND NOT has_truncating",
            "Truncating (excl. CNVs)",
            "Non-truncating (excl. CNVs)",
        )
    if comparison == "cnv_vs_point_mutation":
        return (
            "has_cnv",
            "NOT has_cnv",
            "CNVs (17q del/dup)",
            "Non-CNV variants",
        )
    if comparison == "cnv_deletion_vs_duplication":
        return (
            "has_cnv_deletion",
            "has_cnv_duplication",
            "17q Deletion",
            "17q Duplication",
        )
    raise ValueError(f"Unknown comparison type: {comparison}")
