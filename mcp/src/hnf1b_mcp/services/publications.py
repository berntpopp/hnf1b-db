"""Service functions for the local publication cache.

IMPORTANT: This service serves the LOCAL publication cache ONLY.
It NEVER calls ``/publications/{pmid}/metadata`` (that endpoint triggers a live
PubMed fetch + DB write and is denied by the allowlist).  Use only:
- ``GET /publications/``   – paginated list
- ``GET /phenopackets/by-publication/{pmid}``  – reverse discovery lookup
"""

from __future__ import annotations

from typing import Any, Literal

from hnf1b_mcp.client.api_client import ApiClient
from hnf1b_mcp.client.paths import build_path
from hnf1b_mcp.contract._generated_paths import (
    PHENOPACKETS_BY_PUBLICATION_BY_PMID,
    PUBLICATIONS,
)
from hnf1b_mcp.services.citation import build_citation
from hnf1b_mcp.services.errors import McpToolError
from hnf1b_mcp.services.shaping import (
    DEFAULT_SAMPLE_SIZE,
    budget_page,
    check_window,
    fetch_window,
    sample_with_signal,
)

#: Largest page the backend serves on the list and on the reverse lookup.
MAX_PAGE_SIZE = 1000
_CITING_PAGE = 500

# Default cap on the inline ``citing_individuals`` id list returned by the
# citing_pmid reverse lookup. A foundational publication is cited by many
# individuals (~75 for the most-cited HNF1B paper); dumping the entire id list
# uncapped in every response mode blew the token budget the rest of the server
# respects. The full set is recoverable via include_citing_individuals=true (and
# each id resolves to per-carrier phenotype detail via hnf1b_get_individuals).
_CITING_NOTE = (
    "Showing the first {sample} of {total} citing-individual ids. To get all,"
    " re-call hnf1b_get_publications with the same citing_pmid and"
    " include_citing_individuals=true, then pass the ids to"
    " hnf1b_get_individuals(ids=[...]) for phenotype detail."
)


def _strip_pmid_prefix(raw: str) -> str:
    """Return the bare numeric part of a PMID string.

    Args:
        raw: A PMID string, possibly prefixed with ``"PMID:"``.

    Returns:
        The bare PMID without a leading ``"PMID:"`` prefix.
    """
    # Strip only a LEADING prefix (the documented intent); ``replace`` would
    # corrupt any value that legitimately contained the substring elsewhere.
    return raw.removeprefix("PMID:")


def _shape_publication(
    item: dict[str, Any], response_mode: str = "compact"
) -> dict[str, Any]:
    """Convert a FLAT publication item into an output dict.

    The API returns flat items (no JSON:API ``attributes`` nesting).
    Fields like ``pmid``, ``title``, ``authors``, etc. are top-level keys.

    Token efficiency: ``recommended_citation`` already embeds the journal, year,
    and PMID verbatim, so in ``minimal``/``compact`` modes the separate
    ``journal``/``year``/``date_confidence`` fields (≈30-40% redundant tokens
    when scanning a listing) are dropped. ``standard``/``full`` retain them for
    callers that want to filter/sort on the structured fields.

    Args:
        item: A single flat item from the ``data`` list returned by
            ``GET /publications/``.
        response_mode: One of ``minimal``, ``compact``, ``standard``, ``full``.

    Returns:
        A flat dict with ``pmid``, ``recommended_citation``,
        ``phenopacket_count``, ``uri`` (always), plus ``journal``/``year``/
        ``date_confidence`` in ``standard``/``full``.
    """
    # Items are FLAT — read fields directly from the top-level dict.
    pmid: str = str(item.get("pmid") or "")
    if not pmid:
        raise McpToolError(
            "temporarily_unavailable",
            "the data API returned a publication without a PMID",
        )

    # Build a record for the citation helper.
    pub_record: dict[str, Any] = {
        "pmid": pmid,
        "title": item.get("title"),
        "authors": item.get("authors"),
        "journal": item.get("journal"),
        "year": item.get("year"),
        "doi": item.get("doi"),
    }
    citation_info = build_citation(pub_record)

    bare_pmid = _strip_pmid_prefix(pmid)
    uri = f"hnf1b://publication/PMID:{bare_pmid}"

    shaped: dict[str, Any] = {
        "pmid": pmid,
        "recommended_citation": citation_info["recommended_citation"],
        "phenopacket_count": item.get("phenopacket_count"),
        "uri": uri,
    }
    # Full-text coverage flags are tiny and high-signal — they tell an agent
    # whether hnf1b_get_publication_passages can retrieve body text for this
    # publication — so they ride along in every mode.
    coverage = item.get("coverage")
    if coverage is not None:
        shaped["coverage"] = coverage
        shaped["has_full_text"] = coverage == "full_text"
    if response_mode in ("standard", "full"):
        shaped["date_confidence"] = citation_info["date_confidence"]
        shaped["journal"] = item.get("journal")
        shaped["year"] = item.get("year")
        # The abstract is large (~1.5 KB); include it only in the verbose tiers
        # where the caller has opted into richer-but-fewer records.
        abstract = item.get("abstract")
        if abstract:
            shaped["abstract"] = abstract
    return shaped


#: Sort fields the backend publications list endpoint honors (``-`` prefix =
#: descending). The backend default is ``-phenopacket_count`` (most-cited
#: first), which we surface explicitly so the ordering is never undocumented.
#: This is the single source of truth: it mirrors the backend whitelist
#: ``PUBLICATION_SORT_FIELDS`` in
#: ``backend/app/publications/endpoints/list_route.py`` exactly, and both the
#: typed :data:`PublicationSort` enum below and the capabilities advert
#: (see ``capabilities.py``) are derived from it so the documented sort
#: vocabulary can never drift from what the tool actually honors.
PUBLICATION_SORT_FIELDS: tuple[str, ...] = (
    "phenopacket_count",
    "year",
    "pmid",
    "title",
    "journal",
    "first_added",
)
DEFAULT_PUBLICATION_SORT = "-phenopacket_count"

# Self-describing sort vocabulary for the get_publications tool. Each canonical
# field above appears in BOTH directions: bare = ascending, ``-``-prefixed =
# descending. A typed Literal makes the tool's sort param exactly as
# self-describing as its enum filters, so a client that skips capabilities never
# has to guess ``-year`` and confirm it worked only by reading applied_sort.
#
# mypy requires Literal members to be spelled out (it cannot derive them from
# PUBLICATION_SORT_FIELDS at type-check time), so the two are kept in lockstep
# by a drift-guard test
# (test_publications.py::test_publication_sort_enum_matches_sort_fields) that
# fails fast if either is edited without the other. This is an MCP-local type,
# NOT part of the generated backend contract.
PublicationSort = Literal[
    "phenopacket_count",
    "-phenopacket_count",
    "year",
    "-year",
    "pmid",
    "-pmid",
    "title",
    "-title",
    "journal",
    "-journal",
    "first_added",
    "-first_added",
]


async def list_publications(
    client: ApiClient,
    q: str | None = None,
    filters: dict[str, Any] | None = None,
    offset: int = 0,
    page_size: int = 25,
    sort: str | None = None,
    response_mode: str = "compact",
) -> dict[str, Any]:
    """Return a page of publications from the local DB cache.

    Args:
        client: An :class:`~hnf1b_mcp.client.api_client.ApiClient` instance.
        q: Optional free-text search query forwarded as the ``q`` parameter.
        filters: Optional dict of filter parameters (keys become
            ``filter[key]`` query params).  Recognised keys include
            ``year``, ``year_gte``, ``year_lte``, ``has_doi``.
        offset: 0-based index of the first publication (default 0).
        page_size: Number of items per page; clamped to 1000 (default 25).
        sort: Optional sort expression (e.g. ``-phenopacket_count``, ``year``).
            When ``None`` the backend default ``-phenopacket_count`` applies and
            is echoed in the response so the ordering is explicit.
        response_mode: One of ``minimal``, ``compact``, ``standard``, ``full``;
            controls per-record citation-field trimming.

    Returns:
        A plain dict with keys ``publications`` (list of shaped items),
        ``total`` (from JSON:API meta), ``page`` (the page *offset* falls on),
        ``page_size``, ``applied_sort`` (the ordering actually in effect), and
        the paging keys ``offset``/``returned``/``has_more``/``next_offset``.
    """
    size = check_window(offset, page_size, MAX_PAGE_SIZE)
    # Validate the sort field client-side so a typo returns an actionable
    # invalid_input error instead of an opaque upstream 422 / a silent default.
    if sort is not None:
        bare_field = sort[1:] if sort.startswith("-") else sort
        if bare_field not in PUBLICATION_SORT_FIELDS:
            raise McpToolError(
                "invalid_input",
                f"sort field {bare_field!r} is not sortable; "
                f"choose one of {list(PUBLICATION_SORT_FIELDS)} "
                "(optionally '-'-prefixed for descending)",
                argument="sort",
                choices=list(PUBLICATION_SORT_FIELDS),
            )
    applied_sort = sort or DEFAULT_PUBLICATION_SORT

    params: dict[str, Any] = {"page[size]": size, "sort": applied_sort}
    if q is not None:
        params["q"] = q
    if filters:
        for key, value in filters.items():
            params[f"filter[{key}]"] = value

    rows, total = await fetch_window(
        lambda page: _fetch_page(client, {**params, "page[number]": page}),
        offset,
        size,
    )
    # Trimmed to the mode's char budget: a full page (up to 1000), and especially
    # standard/full pages carrying abstracts, otherwise dwarfs it. ``total`` stays
    # the true server count.
    return budget_page(
        {
            "publications": [_shape_publication(row, response_mode) for row in rows],
            "total": total,
            "page": offset // size + 1,
            "page_size": size,
            "applied_sort": applied_sort,
        },
        "publications",
        offset=offset,
        total=total,
        response_mode=response_mode,
    )


async def _fetch_page(
    client: ApiClient, params: dict[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    """Fetch one page of the publication list; return its rows and the total."""
    body: dict[str, Any] = await client.get(PUBLICATIONS, params=params)
    return body["data"], int(body["meta"]["page"]["totalRecords"])


async def build_pmid_citation_map(client: ApiClient) -> dict[str, dict[str, Any]]:
    """Return a ``bare_pmid -> {recommended_citation, date_confidence, …}`` map.

    Reads the whole local publication cache (cached by the API client's TTL) so
    embedded publication references inside individual records can be enriched to
    the SAME verified citation/date_confidence that ``hnf1b_get_publications``
    reports — eliminating the inconsistency where an inline ref showed
    ``unverified`` while the list showed ``verified``.

    Args:
        client: An :class:`~hnf1b_mcp.client.api_client.ApiClient` instance.

    Returns:
        Mapping of bare PMID (digits) to enrichment fields.
    """
    rows: list[dict[str, Any]] = []
    page = 0
    while True:
        page += 1
        # ``pmid`` is unique, so pages cannot overlap or skip rows.
        batch, total = await _fetch_page(
            client, {"page[number]": page, "page[size]": MAX_PAGE_SIZE, "sort": "pmid"}
        )
        rows.extend(batch)
        if not batch or page * MAX_PAGE_SIZE >= total:
            break
    out: dict[str, dict[str, Any]] = {}
    for item in rows:
        pmid = str(item.get("pmid") or "")
        bare = _strip_pmid_prefix(pmid)
        if not bare:
            continue
        citation_info = build_citation(
            {
                "pmid": pmid,
                "title": item.get("title"),
                "authors": item.get("authors"),
                "journal": item.get("journal"),
                "year": item.get("year"),
                "doi": item.get("doi"),
            }
        )
        out[bare] = {
            "recommended_citation": citation_info["recommended_citation"],
            "date_confidence": citation_info["date_confidence"],
            "journal": item.get("journal"),
            "year": item.get("year"),
        }
    return out


async def get_publication_citing_individuals(
    client: ApiClient,
    pmid: str,
    *,
    response_mode: str = "compact",
    include_citing_individuals: bool = False,
    offset: int = 0,
) -> dict[str, Any]:
    """Return phenopacket IDs that cite a given publication (discovery only).

    Uses the reverse-lookup endpoint ``/phenopackets/by-publication/{pmid}``
    to discover which carrier records reference the publication.
    This is a discovery-only call; it NEVER hits the metadata endpoint.

    Citing-individual token discipline (applies in EVERY response mode):

    * ``include_citing_individuals=False`` (default) — the ``citing_individuals``
      list is SUMMARIZED to the first :data:`DEFAULT_SAMPLE_SIZE` ids. A
      foundational publication cited by many individuals (~75 for the most-cited
      HNF1B paper) would otherwise dump the entire id list uncapped in
      compact/standard with no opt-out, blowing the token budget. ``total``
      always stays the true citing count, and when the full set exceeds the
      sample the response meta carries ``citing_individuals_total`` (== total),
      ``citing_individuals_returned``, ``citing_individuals_truncated: true``, and
      a ``citing_individuals_note`` telling the caller how to recover the rest
      (``include_citing_individuals=true``).
    * ``include_citing_individuals=True`` — the FULL list is returned, still
      bounded by the response mode's char budget; if it must be trimmed to fit,
      ``citing_individuals_truncated`` + a ``dropped_summary`` are emitted (in
      every mode), and ``next_offset`` says where to continue.

    Args:
        client: An :class:`~hnf1b_mcp.client.api_client.ApiClient` instance.
        pmid: The bare PMID (digits only) or ``"PMID:NNN"`` prefixed string.
        response_mode: One of ``minimal``/``compact``/``standard``/``full``;
            controls the char budget applied when *include_citing_individuals*
            is ``True``.
        include_citing_individuals: When ``False`` (default) the
            ``citing_individuals`` list is summarized to a small sample (see
            above) in every mode; when ``True`` the full list is returned,
            budget-bounded with a truncation signal.
        offset: 0-based index of the first id; only used with
            *include_citing_individuals*.

    Returns:
        A plain dict with keys ``pmid`` (the input value),
        ``citing_individuals`` (list of ``phenopacket_id`` strings — a bounded
        sample unless ``include_citing_individuals=True``), and ``total`` (the
        true citing count, unaffected by sampling), the paging keys when the full
        list was asked for, plus the internal ``_meta``
        (and ``_dropped`` when a budget trim occurred) channels the tool wrapper
        consumes.
    """
    bare = _strip_pmid_prefix(pmid)
    path = build_path(PHENOPACKETS_BY_PUBLICATION_BY_PMID, pmid=bare)
    if not include_citing_individuals:
        offset, limit = 0, DEFAULT_SAMPLE_SIZE
    else:
        check_window(offset, 1, 1)
        limit = _CITING_PAGE

    # Rows carry whole phenopackets, so never read more of them than needed; the
    # response states the true total.
    citing: list[str] = []
    while True:
        try:
            body: dict[str, Any] = await client.get(
                path, params={"skip": offset + len(citing), "limit": limit}
            )
        except McpToolError as exc:
            # The shared client raises a generic, value-less not_found on 404.
            # Re-raise the rich form (field + offending pmid) to match get_variant,
            # so callers learn WHICH pmid was missing.
            if exc.code == "not_found":
                raise McpToolError(
                    "not_found",
                    f"publication '{pmid}' not found",
                    field="citing_pmid",
                ) from exc
            raise
        total = int(body["total"])
        rows: list[dict[str, Any]] = body["data"]
        citing.extend(row["phenopacket_id"] for row in rows)
        done = not rows or offset + len(citing) >= total
        if done or not include_citing_individuals:
            break

    result: dict[str, Any] = {
        "pmid": pmid,
        "citing_individuals": citing,
        "total": total,
    }
    # Citing-individual token discipline — mode-INDEPENDENT. ``total`` (the true
    # citing count) is preserved in every branch; only the inline id LIST is
    # bounded, matching get_variant's carrier discipline (shared helper).
    if not include_citing_individuals:
        result["citing_individuals"], signal = sample_with_signal(
            citing,
            total,
            key_prefix="citing_individuals",
            note=_CITING_NOTE,
        )
        if signal:
            result["_meta"] = signal
        return result

    result = budget_page(
        result,
        "citing_individuals",
        offset=offset,
        total=total,
        response_mode=response_mode,
    )
    if result["has_more"]:
        result["_meta"] = {
            "citing_individuals_truncated": True,
            "citing_individuals_total": total,
            "citing_individuals_returned": result["returned"],
        }
    return result
