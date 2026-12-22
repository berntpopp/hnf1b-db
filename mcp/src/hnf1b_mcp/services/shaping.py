"""Token-cost controls: response modes, char budgets, meta block."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal, TypeVar

from ..config import char_budget
from .errors import McpToolError

_T = TypeVar("_T")

MODES = ("minimal", "compact", "standard", "full")
DEFAULT_MODE = "compact"

#: Schema-visible enum for the ``response_mode`` parameter shared by every tool.
#: Typing a tool param with this Literal makes the four valid values appear in
#: the tool's JSON input schema (so a client/agent can autocomplete and a typo is
#: rejected at validation time), instead of an opaque ``string``. Kept in lockstep
#: with :data:`MODES` by a drift-guard test (``set(get_args(ResponseMode)) ==
#: set(MODES)``); ``resolve_mode`` remains the runtime guard (Literal is a ``str``
#: subtype, so the two compose).
ResponseMode = Literal["minimal", "compact", "standard", "full"]

# Default cap for an inline id list (carrier ids, citing-individual ids, …) shown
# without an explicit opt-in. A heavily-populated list (e.g. the recurrent 17q12
# deletion carries ~379 individuals ≈ 7.5 KB of bare ids, or a foundational
# publication cited by ~75 individuals) would otherwise dump the ENTIRE list in
# every response mode with no opt-out, blowing the token budget the rest of the
# server respects. Callers recover the full set via the tool's include_* flag.
DEFAULT_SAMPLE_SIZE = 10


def sample_with_signal(
    items: list[_T],
    total: int,
    *,
    key_prefix: str,
    note: str,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
) -> tuple[list[_T], dict[str, Any]]:
    """Down-sample an inline list to a bounded sample with a meta signal.

    The reusable sample/signal pattern shared by every tool that ships an inline
    id list (carrier ids, citing-individual ids, …): when *items* exceeds
    *sample_size*, return only the first *sample_size* entries plus a
    machine-readable meta block (``{key_prefix}_total`` / ``{key_prefix}_returned``
    / ``{key_prefix}_truncated`` / ``{key_prefix}_note``) that tells the agent the
    omission happened and exactly how to recover the full set. When the list
    is complete and fits (``len(items) <= sample_size``) it is returned whole with an
    EMPTY signal, so the caller never emits a spurious truncation flag.

    Args:
        items: The full list of items (or whatever subset was fetched).
        total: The authoritative total count; used for the ``{key_prefix}_total``
            signal and the *note*, which may exceed ``len(items)`` if the upstream
            fetch itself was bounded.
        key_prefix: The meta-key prefix (e.g. ``"carriers"`` →
            ``carriers_total``/``carriers_returned``/``carriers_truncated``/
            ``carriers_note``).
        note: The recovery-pointer prose. Supports ``{sample}``/``{total}``
            ``str.format`` placeholders, filled with the sampled length and
            *total*.
        sample_size: Maximum number of entries to keep
            (default :data:`DEFAULT_SAMPLE_SIZE`).

    Returns:
        ``(sampled, signal)`` — *sampled* is the (possibly shortened) list and
        *signal* is the meta dict to merge (empty when no truncation occurred).
    """
    if len(items) <= sample_size and total <= len(items):
        return items, {}
    sampled = items[:sample_size]
    return sampled, {
        f"{key_prefix}_total": total,
        f"{key_prefix}_returned": len(sampled),
        f"{key_prefix}_truncated": True,
        f"{key_prefix}_note": note.format(sample=len(sampled), total=total),
    }


def resolve_mode(requested: str | None) -> str:
    """Validate/normalize a requested response_mode.

    Args:
        requested: The response_mode string to validate, or None for default.

    Returns:
        A validated response_mode string.

    Raises:
        McpToolError: If *requested* is not one of the known MODES.
    """
    if requested is None:
        return DEFAULT_MODE
    if requested not in MODES:
        raise McpToolError(
            "invalid_input",
            f"response_mode must be one of {MODES}",
            argument="response_mode",
        )
    return requested


def json_size(obj: Any) -> int:
    """Return the length of *obj* as JSON, the unit all budgets are counted in."""
    return len(json.dumps(obj, default=str))


#: ``json.dumps`` joins list items with ``", "``.
SEPARATOR_SIZE = 2


def fit_prefix(costs: Sequence[int], available: int, keep_min: int = 0) -> int:
    """Return how many leading list items fit into *available* characters.

    Args:
        costs: Serialized size of each item, in order.
        available: Characters left for the list's items and separators.
        keep_min: Number of items kept even when they do not fit.

    Returns:
        The length of the longest prefix that fits, at least *keep_min* (or all
        items when there are fewer).
    """
    used = 0
    fitting = 0
    for cost in costs:
        used += cost + (SEPARATOR_SIZE if fitting else 0)
        if used > available:
            break
        fitting += 1
    return max(fitting, min(keep_min, len(costs)))


def apply_budget(
    payload: dict[str, Any],
    max_chars: int,
    list_keys: list[str],
    *,
    keep_min: int = 0,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Trim the largest list fields until payload fits max_chars.

    Each item is serialized once, so the cost is linear in the payload size.

    Args:
        payload: The data dict to potentially trim.
        max_chars: Maximum allowed serialized character count.
        list_keys: Keys in *payload* whose list values may be trimmed; a later
            key is only trimmed when emptying the earlier ones was not enough.
        keep_min: Minimum number of items to retain in EACH trimmed list, even
            when a single item already exceeds ``max_chars``. Guards the
            "never empty when a real match exists" contract — e.g. a retrieval
            endpoint must still return its top-ranked hit (with a truncation
            signal) rather than an empty list. Defaults to 0 (unbounded trim).

    Returns:
        A tuple of (shaped_payload, dropped_summary) where dropped_summary
        is None if no trimming was needed.
    """
    total = json_size(payload)
    if total <= max_chars:
        return payload, None
    dropped = 0
    shaped: dict[str, Any] = dict(payload)
    for key in list_keys:
        if total <= max_chars:
            break
        items = list(shaped.get(key) or [])
        if not items:
            continue
        costs = [json_size(item) for item in items]
        items_size = sum(costs) + SEPARATOR_SIZE * (len(items) - 1)
        kept = fit_prefix(costs, max_chars - (total - items_size), keep_min)
        if kept == len(items):
            continue
        shaped[key] = items[:kept]
        dropped += len(items) - kept
        kept_size = sum(costs[:kept]) + SEPARATOR_SIZE * max(kept - 1, 0)
        total -= items_size - kept_size
    summary: dict[str, Any] | None = (
        {"dropped_records": dropped, "reason": "max_response_chars"}
        if dropped
        else None
    )
    return shaped, summary


# ---------------------------------------------------------------------------
# Paging
# ---------------------------------------------------------------------------

#: Characters kept free for the ``data_class`` tag that ``run_tool`` adds.
ENVELOPE_RESERVE = 64


def check_window(offset: int, page_size: int, max_page_size: int) -> int:
    """Validate a list window and return the effective page size.

    Args:
        offset: 0-based index of the first requested record.
        page_size: Requested number of records.
        max_page_size: Largest page the tool serves; bigger requests are capped
            (the result echoes the effective ``page_size``).

    Returns:
        ``min(page_size, max_page_size)``.

    Raises:
        McpToolError: ``invalid_input`` for a negative offset or a page size
            below 1.
    """
    if offset < 0:
        raise McpToolError("invalid_input", "offset must be >= 0", argument="offset")
    if page_size < 1:
        raise McpToolError(
            "invalid_input", "page_size must be >= 1", argument="page_size"
        )
    return min(page_size, max_page_size)


async def fetch_window(
    fetch_page: Callable[[int], Awaitable[tuple[list[_T], int]]],
    offset: int,
    size: int,
) -> tuple[list[_T], int]:
    """Read ``[offset, offset + size)`` from an endpoint that serves whole pages.

    A window left behind by a budget-trimmed answer rarely starts on a page
    boundary, so it can span two backend pages.

    Args:
        fetch_page: Fetches one 1-based page of *size* rows; returns the rows and
            the total number of records.
        offset: 0-based index of the first record.
        size: Page size.

    Returns:
        The rows of the window and the total number of records.
    """
    page, skip = divmod(offset, size)
    rows, total = await fetch_page(page + 1)
    if skip and (page + 1) * size < total:
        more, _ = await fetch_page(page + 2)
        rows = rows + more
    return rows[skip : skip + size], total


def page_info(offset: int, consumed: int, returned: int, total: int) -> dict[str, Any]:
    """Describe a list window so the caller can continue exactly after it.

    Args:
        offset: 0-based index of the first record of the window.
        consumed: Records of the list this answer has dealt with, i.e. returned
            or found to be gone. Never includes records dropped by the budget.
        returned: Records actually present in the answer.
        total: Number of records in the whole list.

    Returns:
        ``offset``, ``returned``, ``has_more`` and ``next_offset`` (``None`` when
        nothing is left).
    """
    next_offset = offset + consumed
    has_more = consumed > 0 and next_offset < total
    return {
        "offset": offset,
        "returned": returned,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def budget_page(
    result: dict[str, Any], key: str, *, offset: int, total: int, response_mode: str
) -> dict[str, Any]:
    """Fit the record list of a page into the mode's budget and add paging keys.

    Args:
        result: The payload; ``result[key]`` holds the fetched window.
        key: Name of the record list.
        offset: 0-based index of the window's first record.
        total: Number of records in the whole list.
        response_mode: Response mode whose character budget applies.

    Returns:
        The payload with ``offset``/``returned``/``has_more``/``next_offset``
        describing what is really in it, plus ``_dropped`` when it was trimmed.
        At least one record is kept, so a caller following ``next_offset`` always
        makes progress.
    """
    count = len(result[key])
    result = {**result, **page_info(offset, count, count, total)}
    budget = char_budget(response_mode) - ENVELOPE_RESERVE
    result, dropped = apply_budget(result, budget, [key], keep_min=1)
    if dropped is not None:
        count = len(result[key])
        result.update(page_info(offset, count, count, total))
        result["_dropped"] = dropped
    return result


def build_meta(
    response_mode: str,
    effective_chars: int,
    dropped: dict[str, Any] | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the meta block echoed in every payload.

    Args:
        response_mode: The resolved response_mode string.
        effective_chars: Number of characters in the shaped payload (the data
            portion plus ``data_class``; the self-referential ``meta`` block is
            excluded).
        dropped: Optional dropped_summary dict from apply_budget. When present a
            ``truncated`` flag is added so a caller never mistakes a budget-
            trimmed payload for a complete one.
        extra: Optional service-supplied meta fields to merge verbatim. Used to
            make otherwise-silent server behavior visible — e.g.
            ``applied_sort`` / ``ignored_params`` for parameters the upstream
            API does not honor, or ``total_available_chars`` for truncation.

    Returns:
        A meta dict with response_mode, effective_chars, optional
        dropped_summary/truncated, and any merged *extra* fields.
    """
    meta: dict[str, Any] = {
        "response_mode": response_mode,
        "effective_chars": effective_chars,
    }
    if extra:
        for key, value in extra.items():
            if value is not None:
                meta[key] = value
    if dropped:
        meta["dropped_summary"] = dropped
        meta["truncated"] = True
    return meta
