"""MCP tools for retrieving HNF1B-db individual phenopacket records."""

from __future__ import annotations

import re
from typing import Any, Literal

from fastmcp import FastMCP

from hnf1b_mcp.client.api_client import ApiClient
from hnf1b_mcp.contract import SexFilter
from hnf1b_mcp.contract._generated_paths import PHENOPACKETS_SEARCH
from hnf1b_mcp.services import individuals as individuals_service
from hnf1b_mcp.services.dataclass import DataClass
from hnf1b_mcp.services.errors import McpToolError
from hnf1b_mcp.services.safe_tool import run_tool
from hnf1b_mcp.services.shaping import (
    ResponseMode,
    check_window,
    page_info,
    resolve_mode,
)

# Canonical HPO term-ID shape: "HP:" + exactly 7 digits (e.g. HP:0000107).
_HPO_ID_RE = re.compile(r"^HP:\d{7}$")

#: Ids read per search page. Id-only pages may be large; a backend that does not
#: know ``ids_only`` refuses that size and is asked again for pages of full
#: documents, which it limits to the smaller size.
_PAGE = 1000
_LEGACY_PAGE = 100

#: Cap on the ids enumerated per HPO term, so an honest total cannot trigger an
#: unbounded crawl. Far above the size of the cohort.
_MAX_IDS_PER_TERM = 5000

#: Most distinct HPO terms per call; each one costs at least one search request.
_MAX_HPO_IDS = 20


async def _collect_matches(
    client: ApiClient, hpo_id: str, include_excluded: bool
) -> tuple[list[str], bool]:
    """Enumerate every published phenopacket id matching one HPO term.

    Args:
        client: The API client.
        hpo_id: A well-formed HPO term id.
        include_excluded: Whether confirmed-absent annotations match too.

    Returns:
        The ids and whether enumeration stopped at :data:`_MAX_IDS_PER_TERM`.
    """
    base = {"hpo_id": hpo_id, "include_excluded": include_excluded}
    window: dict[str, Any] = {"page[size]": _PAGE, "ids_only": True}
    try:
        resp = await client.get(PHENOPACKETS_SEARCH, params={**base, **window})
    except McpToolError as exc:
        if exc.code != "invalid_input":
            raise
        window = {"page[size]": _LEGACY_PAGE}
        resp = await client.get(PHENOPACKETS_SEARCH, params={**base, **window})
    ids: list[str] = []
    while True:
        ids.extend(item["id"] for item in resp["data"] if item.get("id"))
        page_meta = resp["meta"]["page"]
        cursor = page_meta.get("endCursor")
        if not page_meta.get("hasNextPage") or not cursor:
            return ids, False
        if len(ids) >= _MAX_IDS_PER_TERM:
            return ids, True
        resp = await client.get(
            PHENOPACKETS_SEARCH, params={**base, **window, "page[after]": cursor}
        )


def register(mcp: FastMCP, client: ApiClient | None) -> None:
    """Register individual phenopacket retrieval and cohort-discovery tools on *mcp*.

    Args:
        mcp: The :class:`~fastmcp.FastMCP` application instance.
        client: The :class:`~hnf1b_mcp.client.api_client.ApiClient` used to
            communicate with the HNF1B-db REST API, or *None* during
            registration-only scenarios (e.g. capability introspection).
    """

    @mcp.tool(
        name="hnf1b_get_individual",
        annotations={
            "title": "Get HNF1B Individual (phenopacket)",
            "readOnlyHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def hnf1b_get_individual(
        phenopacket_id: str,
        include_phenotypes: bool = True,
        include_variants: bool = True,
        include_measurements: bool = True,
        include_publications: bool = True,
        response_mode: ResponseMode | None = None,
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """Retrieve the full phenopacket record for a single individual.

        Fetches by phenopacket_id.

        Fetches authoritative curated data for one HNF1B-db individual from the
        ``/phenopackets/{phenopacket_id}`` endpoint and returns a compact shaped
        record.  Use ``hnf1b_get_individuals`` to retrieve multiple records in a
        single call, or ``hnf1b_find_individuals_by_phenotype`` to discover
        individuals sharing a given HPO phenotype.

        Args:
            phenopacket_id: The phenopacket identifier to look up.
            include_phenotypes: Include the ``phenotypic_features`` list in the
                response.  Defaults to ``True``.
            include_variants: Include the ``variants`` list extracted from
                genomic interpretations.  Defaults to ``True``.
            include_measurements: Include the ``measurements`` list.  Defaults
                to ``True``.
            include_publications: Include the ``publications`` list extracted
                from ``metaData.externalReferences`` (PMID entries only).
                Defaults to ``True``.
            response_mode: Response verbosity — one of ``minimal``,
                ``compact``, ``standard``, ``full``.  Defaults to ``compact``.
            fields: Optional explicit top-level field allow-list (e.g.
                ``["variants"]``) for precise token control; replaces the mode's
                field set. ``phenopacket_id`` and ``uri`` are always kept;
                unknown names are listed in ``meta.unknown_fields``.

        Returns:
            A dict with keys ``phenopacket_id``, ``subject``, ``diseases``,
            ``uri``, and conditionally ``phenotypic_features`` (observed),
            ``excluded_features`` (EXCLUDED / confirmed-negative phenotypes —
            clinically meaningful "ruled out" findings, distinct from simply
            unmentioned), ``feature_counts``, ``variants``, ``measurements``,
            ``publications``, plus ``data_class`` and ``meta``.
            ``response_mode`` genuinely trims the field set: ``minimal`` =
            id + subject + uri; ``compact`` adds diseases / observed phenotypes /
            variants / feature_counts AND the ``excluded_features`` list (so a
            negative finding is visible, not just counted); ``standard`` adds
            publications; ``full`` adds measurements and everything else.
            In ``compact``/``standard`` a long ``excluded_features`` list is
            sampled to the first 10 (``feature_counts.excluded`` stays the true
            total; ``meta`` then carries ``excluded_features_total`` /
            ``excluded_features_returned`` / ``excluded_features_truncated`` /
            ``excluded_features_note`` — recover the full list via
            ``response_mode='full'``). ``include_*`` flags are explicit opt-outs
            applied on top of the mode. Embedded publications carry the same
            verified ``recommended_citation`` / ``date_confidence`` as
            ``hnf1b_get_publications``.
        """
        mode = resolve_mode(response_mode)
        return await run_tool(
            lambda: individuals_service.get_individual(
                client,  # type: ignore[arg-type]
                phenopacket_id,
                include_phenotypes=include_phenotypes,
                include_variants=include_variants,
                include_measurements=include_measurements,
                include_publications=include_publications,
                response_mode=mode,
                fields=fields,
            ),
            data_class=DataClass.CURATED,
            response_mode=mode,
        )

    @mcp.tool(
        name="hnf1b_get_individuals",
        annotations={
            "title": "Get/List HNF1B Individuals",
            "readOnlyHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def hnf1b_get_individuals(
        ids: list[str] | None = None,
        sex: SexFilter | None = None,
        has_variants: bool | None = None,
        page_size: int = 25,
        offset: int = 0,
        expand: bool = False,
        dedupe_publications: bool = False,
        response_mode: ResponseMode | None = None,
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """Retrieve a list of HNF1B-db individuals by IDs or with optional filters.

        With ``ids`` the named records are returned.  Otherwise the matching
        individuals are listed: as id-only stubs, or with their content when
        ``expand=True`` (or when ``fields`` names a content field).  To read
        everything, repeat the call with ``offset`` set to the returned
        ``next_offset`` until ``has_more`` is false.  Use
        ``hnf1b_find_individuals_by_phenotype`` to first discover individuals
        sharing a given HPO term before fetching them.

        Args:
            ids: Optional list of up to 200 phenopacket IDs.  The
                ``sex`` / ``has_variants`` filters are applied to the batch too
                (and echoed in ``meta.applied_filters``), so a filtered id set is
                never silently returned unfiltered.
            sex: Filter by biological sex — one of ``"MALE"`` or ``"FEMALE"``.
                An invalid value returns an ``invalid_input`` error. Applied in
                both the batch (``ids``) and discovery paths.
            has_variants: Filter to individuals with (``True``) or without
                (``False``) recorded variants.  Applied in both paths.
            page_size: Maximum number of results per page when listing.
                Defaults to 25; larger values are capped at 1000 stubs or 100
                records with content.
            offset: 0-based index of the first result.  Defaults to 0.
            expand: When listing, return the records' content rather than id
                stubs.  Defaults to ``False``.
            dedupe_publications: Hoist unique publications to a top-level
                ``publications`` list and replace per-record publications with
                ``publication_refs`` (PMID strings).  Defaults to ``False``.
            response_mode: Response verbosity — one of ``minimal``,
                ``compact``, ``standard``, ``full``.  Defaults to ``compact``.
                The mode's char budget is ENFORCED: the individuals list is
                trimmed to fit (with a ``meta.truncated`` signal and
                ``next_offset`` pointing at the first record left out).
            fields: Optional explicit top-level field allow-list applied to
                every record (e.g. ``["variants"]`` to enumerate variant ids
                without phenotypes/measurements). Highest-leverage token control
                for slicing tasks. ``phenopacket_id``/``uri`` are always kept;
                unknown names are listed in ``meta.unknown_fields``.

        Returns:
            A dict with keys ``individuals``, ``total``, ``page_size``,
            ``offset``, ``returned``, ``has_more``, ``next_offset``, and —
            when ``ids`` was supplied — ``requested`` (count) and ``not_found``
            (the requested ids the batch endpoint did not return, so missing
            ids are never silently dropped). Also ``publications`` when
            ``dedupe_publications=True``, plus ``data_class`` and ``meta``.
            ``minimal``/``compact``/``standard`` modes return progressively
            smaller per-record field sets; ``full`` returns every field.
        """
        filters: dict[str, Any] = {}
        if sex is not None:
            filters["sex"] = sex
        if has_variants is not None:
            filters["has_variants"] = has_variants

        mode = resolve_mode(response_mode)
        return await run_tool(
            lambda: individuals_service.get_individuals(
                client,  # type: ignore[arg-type]
                ids=ids,
                filters=filters or None,
                page_size=page_size,
                offset=offset,
                expand=expand,
                dedupe_publications=dedupe_publications,
                response_mode=mode,
                fields=fields,
            ),
            data_class=DataClass.CURATED,
            response_mode=mode,
        )

    @mcp.tool(
        name="hnf1b_find_individuals_by_phenotype",
        annotations={
            "title": "Find Individuals by HPO Phenotype",
            "readOnlyHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def hnf1b_find_individuals_by_phenotype(
        hpo_ids: list[str],
        page_size: int = 25,
        offset: int = 0,
        include_excluded: bool = False,
        match_mode: Literal["any", "all"] = "any",
        response_mode: ResponseMode | None = None,
    ) -> dict[str, Any]:
        """Cohort discovery: find individuals sharing one or more HPO phenotype terms.

        Queries the ``/phenopackets/search`` discovery endpoint once per
        supplied HPO term ID, collects the matching phenopacket IDs, then
        aggregates them according to ``match_mode`` before fetching
        authoritative content for the resulting cohort via the batch endpoint.
        Suitable for building HPO-matched cohorts for downstream analysis.

        Args:
            hpo_ids: 1 to 20 distinct HPO term IDs (e.g. ``["HP:0000083",
                "HP:0000107"]``).
            page_size: Maximum number of individuals to return.  Defaults to
                25, capped at 100.
            offset: 0-based index into the matched cohort; pass the returned
                ``next_offset`` to read on.  Defaults to 0.
            include_excluded: When ``False`` (default) a term matches only when
                it is PRESENT (``excluded=false``); confirmed-absent annotations
                (``excluded=true``) are NOT treated as matches. Set ``True`` to
                also match explicitly-excluded features.
            match_mode: How per-term match sets are combined. ``"any"``
                (default) = **OR / union**: an individual matches if it carries
                *any* supplied term. ``"all"`` = **AND / intersection**: an
                individual matches only if it carries *every* distinct supplied
                term; with a single term the two modes are identical.
                CAVEAT for ``"all"``: per-term enumeration is page-capped (see
                ``_meta.total_is_capped``). If a term's match set was truncated
                by the cap, the intersection may be **under-inclusive** — a true
                match can be wrongly excluded because its id never appeared in
                the capped page window. When ``capped`` is signalled, treat an
                ``"all"`` cohort as a lower bound and re-run with narrower terms.
            response_mode: Response verbosity — one of ``minimal``,
                ``compact``, ``standard``, ``full``.  Defaults to ``compact``.

        Returns:
            A dict with keys ``individuals`` (the requested window of the
            matched cohort), ``total`` (the **full** count of matched
            individuals, not the returned page), ``returned`` (records
            actually returned), ``offset``, ``has_more``, ``next_offset``,
            ``match_mode`` (echoes the requested ``"any"``/``"all"``),
            ``hpo_ids`` (echoed), ``unmatched_hpo_ids`` (well-formed terms that
            matched zero individuals — under ``"all"`` any such term also forces
            an empty intersection), plus ``page_size``, ``data_class`` and
            ``meta``. A malformed HPO ID (not ``HP:`` + 7 digits) returns an
            ``invalid_input`` error (with a hint to resolve free text via
            ``hnf1b_resolve_terms``), distinct from a real empty cohort which
            returns ``total: 0``.
        """
        resolved = resolve_mode(response_mode)

        async def handler() -> dict[str, Any]:
            # Validate HPO ID shape FIRST so a malformed term (e.g. "renal cyst")
            # returns invalid_input — never total:0, which is indistinguishable
            # from a real empty cohort and would read as a confident wrong answer.
            malformed = [h for h in hpo_ids if not _HPO_ID_RE.match(h)]
            if malformed:
                raise McpToolError(
                    "invalid_input",
                    f"not valid HPO term IDs: {malformed}. Expected 'HP:' + 7"
                    " digits (e.g. 'HP:0000107').",
                    field="hpo_ids",
                    hint=(
                        "resolve free-text phenotypes to HPO IDs first via"
                        " hnf1b_resolve_terms(text=..., vocabulary='hpo')"
                    ),
                )

            terms = list(dict.fromkeys(hpo_ids))
            if not 1 <= len(terms) <= _MAX_HPO_IDS:
                raise McpToolError(
                    "invalid_input",
                    f"hpo_ids needs 1 to {_MAX_HPO_IDS} distinct terms,"
                    f" got {len(terms)}",
                    field="hpo_ids",
                )
            size = check_window(
                offset, page_size, individuals_service.MAX_RECORD_PAGE_SIZE
            )

            # First-seen-order union accumulator (preserves deterministic order
            # of ids across all terms) and a per-id count of how many DISTINCT
            # terms matched it (the basis for the AND/intersection path).
            seen: dict[str, None] = {}
            term_count: dict[str, int] = {}
            capped = False
            # Track per-term hits so a well-formed but unmatched HPO id (e.g.
            # HP:9999999) is reported in unmatched_hpo_ids rather than silently
            # vanishing into an empty cohort indistinguishable from a real match.
            per_term_hit: dict[str, bool] = {}
            # Iterate DISTINCT terms in first-seen order so each unique term
            # increments term_count EXACTLY ONCE — a repeated input term must
            # not inflate the count past `distinct_terms` and wrongly fail the
            # `== len(terms)` intersection keep-condition below.
            for hpo_id in terms:
                matched, term_capped = await _collect_matches(
                    client,  # type: ignore[arg-type]
                    hpo_id,
                    include_excluded,
                )
                capped = capped or term_capped
                per_term_hit[hpo_id] = bool(matched)
                # Dedupe WITHIN one term's pages before counting so a duplicate
                # id inside a single term cannot inflate term_count and falsely
                # satisfy the cross-term intersection.
                for item_id in dict.fromkeys(matched):
                    if item_id not in seen:
                        seen[item_id] = None
                    term_count[item_id] = term_count.get(item_id, 0) + 1
            if match_mode == "all":
                # Keep only ids matched by EVERY distinct supplied term; iterate
                # `seen` so first-seen input order is preserved.
                merged_ids = [
                    item_id
                    for item_id in seen
                    if term_count.get(item_id, 0) == len(terms)
                ]
            else:
                merged_ids = list(seen.keys())
            # Deterministic input-order list of well-formed HPO ids that matched
            # zero individuals. Always emitted on both return paths. Under "all"
            # any such term also collapses the intersection to empty (correct).
            unmatched_hpo_ids = [h for h, hit in per_term_hit.items() if not hit]
            total = len(merged_ids)
            window = merged_ids[offset : offset + size]

            # Build the capped signal ONCE so BOTH return paths surface it
            # identically. Capping most often makes the "all" intersection come
            # back EMPTY (a true member's id fell outside the capped window for
            # one term), so the empty path MUST carry the same caveat — otherwise
            # a capping-induced empty reads as a confident "0 carry all terms".
            capped_meta: dict[str, Any] | None = None
            if capped:
                note = (
                    f"match enumeration stopped at {_MAX_IDS_PER_TERM} per HPO"
                    " term; total is a lower bound"
                )
                if match_mode == "all":
                    # Under intersection a capped (incomplete) per-term set can
                    # WRONGLY exclude a true match, so the AND cohort may be
                    # under-inclusive — flag it instead of silently dropping it.
                    note += (
                        ". Under match_mode='all' the intersection may be"
                        " under-inclusive (a true match can be excluded if its id"
                        " fell outside the capped page window)"
                    )
                capped_meta = {"total_is_capped": True, "note": note}

            scope: dict[str, Any] = {
                "total": total,
                "page_size": size,
                "match_mode": match_mode,
                "hpo_ids": list(hpo_ids),
                "unmatched_hpo_ids": unmatched_hpo_ids,
            }
            if window:
                result = await individuals_service.get_individuals(
                    client,  # type: ignore[arg-type]
                    ids=window,
                    page_size=size,
                    response_mode=resolved,
                )
            else:
                result = {"individuals": []}
            records = result["individuals"]
            # The batch call describes its own page; describe the cohort instead.
            # Budget-dropped records are not consumed, so the next call starts
            # right after the last returned one; ids that vanished meanwhile are.
            consumed = len(window)
            if "_dropped" in result:
                consumed = window.index(records[-1]["phenopacket_id"]) + 1
            result.update(scope)
            result.update(page_info(offset, consumed, len(records), total))
            if capped_meta is not None:
                result["_meta"] = {**result.get("_meta", {}), **capped_meta}
            return result

        return await run_tool(
            handler,
            data_class=DataClass.CURATED,
            response_mode=resolved,
        )
