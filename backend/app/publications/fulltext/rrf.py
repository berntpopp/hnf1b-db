"""Reciprocal Rank Fusion for hybrid passage retrieval.

This module fuses two independently ranked passage lists (a lexical leg and a
dense leg) into a single ranking via Reciprocal Rank Fusion (RRF), optionally
adding per-section boosts that decide between passages with nearly equal fused
scores (e.g. in favour of the abstract).

The module is pure: it performs no I/O and depends only on the standard
library.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def rrf_fuse(
    lexical_ids: Sequence[str],
    dense_ids: Sequence[str],
    *,
    k: int = 60,
    section_by_id: Mapping[str, str] | None = None,
    section_boosts: Mapping[str, float] | None = None,
    lexical_ranks: Mapping[str, int] | None = None,
) -> list[tuple[str, float]]:
    """Fuse two ranked passage-id lists via Reciprocal Rank Fusion.

    Each input list is ranked best-first, so the first element has rank 1. For
    every passage id, the fused score is the sum over the legs it appears in of
    ``1 / (k + rank)`` (rank is 1-based). When both ``section_by_id`` and
    ``section_boosts`` are provided, the passage's score is multiplied by
    ``1 + section_boosts.get(section_by_id.get(passage_id), 0.0)``.

    The boost is relative because RRF terms are small: neighbouring ranks differ
    by less than 0.0003 at ``k=60``. An added constant of 0.006 would lift a
    passage over 35 better matches, whereas a factor of 1.006 only decides
    between passages that match about equally well.

    A passage that is ranked in only one leg contributes a single RRF term; a
    passage that appears multiple times within one leg contributes only its
    best (lowest) rank from that leg. When ``dense_ids`` is empty the fusion is
    lexical-only, but section boosts are still applied.

    Args:
        lexical_ids: Passage ids from the lexical leg, ranked best-first.
        dense_ids: Passage ids from the dense leg, ranked best-first. May be
            empty for lexical-only fusion.
        k: RRF damping constant; must be greater than 0.
        section_by_id: Optional mapping from passage id to its canonical
            section label. Required (together with ``section_boosts``) for
            section boosts to apply.
        section_boosts: Optional mapping from section label to a relative
            score boost (0.006 = +0.6 %). Required (together with
            ``section_by_id``) for section boosts to apply.
        lexical_ranks: Optional ranks to use for the lexical leg instead of the
            list positions, so that equally good matches can share a rank.

    Returns:
        A list of ``(passage_id, score)`` tuples for the union of all ids,
        sorted by score descending with ties broken by passage id ascending for
        determinism. Each passage id appears exactly once.

    Raises:
        ValueError: If ``k`` is not greater than 0.
    """
    if k <= 0:
        raise ValueError("k must be > 0")

    scores: dict[str, float] = {}
    for leg, ranks in ((lexical_ids, lexical_ranks), (dense_ids, None)):
        seen_in_leg: set[str] = set()
        for position, passage_id in enumerate(leg, start=1):
            if passage_id in seen_in_leg:
                continue
            seen_in_leg.add(passage_id)
            rank = ranks[passage_id] if ranks is not None else position
            scores[passage_id] = scores.get(passage_id, 0.0) + 1.0 / (k + rank)

    if section_by_id is not None and section_boosts is not None:
        for passage_id in scores:
            section = section_by_id.get(passage_id)
            if section is not None:
                scores[passage_id] *= 1.0 + section_boosts.get(section, 0.0)

    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
