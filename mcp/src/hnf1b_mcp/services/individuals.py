"""Service functions for retrieving and shaping individual phenopacket records."""

from __future__ import annotations

from typing import Any

from ..client.api_client import ApiClient
from ..client.paths import build_path
from ..config import char_budget
from ..contract._generated_paths import (
    PHENOPACKETS,
    PHENOPACKETS_BATCH,
    PHENOPACKETS_BY_PHENOPACKET_ID,
    PHENOPACKETS_SEARCH,
)
from . import publications as publications_service
from .citation import build_citation
from .errors import McpToolError
from .shaping import (
    DEFAULT_SAMPLE_SIZE,
    ENVELOPE_RESERVE,
    SEPARATOR_SIZE,
    check_window,
    fetch_window,
    fit_prefix,
    json_size,
    page_info,
    sample_with_signal,
)

#: Largest page of id-only stubs / of records with full content. A full record is
#: around 12 KB upstream, so the latter bounds what one call can load.
MAX_STUB_PAGE_SIZE = 1000
MAX_RECORD_PAGE_SIZE = 100
_MIN_STUB_CHARS = 50  # below the size of ``{"phenopacket_id": …, "uri": …}``
#: Most ids accepted by one batch call, and how many go into one upstream request.
MAX_IDS = 200
_BATCH_CHUNK = 100
#: Most distinct HPO terms per cohort query; each costs at least one request.
MAX_HPO_IDS = 20

# Per-mode field policy for a shaped individual record. ``full`` keeps every
# field (identity projection); the narrower modes drop the largest sections so
# response_mode is a real lever, not a no-op. ``publication_refs`` is retained
# whenever publications would be (dedupe_publications hoists them).
_INDIVIDUAL_FIELDS_BY_MODE: dict[str, tuple[str, ...]] = {
    "minimal": ("phenopacket_id", "subject", "uri"),
    "compact": (
        "phenopacket_id",
        "subject",
        "diseases",
        "phenotypic_features",
        "excluded_features",
        "feature_counts",
        "variants",
        "uri",
    ),
    "standard": (
        "phenopacket_id",
        "subject",
        "diseases",
        "phenotypic_features",
        "excluded_features",
        "feature_counts",
        "variants",
        "publications",
        "uri",
    ),
}

#: Every top-level field an individual record can have. ``publication_refs``
#: exists only when ``dedupe_publications`` hoists the publications.
INDIVIDUAL_FIELDS: tuple[str, ...] = (
    "phenopacket_id",
    "subject",
    "diseases",
    "phenotypic_features",
    "excluded_features",
    "feature_counts",
    "measurements",
    "variants",
    "publications",
    "publication_refs",
    "uri",
)

# Fields always kept so a projected record stays chainable/identifiable.
# ``_meta`` is an internal control channel (truncation signals, applied filters)
# that ``run_tool`` pops and hoists into the public ``meta`` block; it must never
# be projected away, or an explicit ``fields=`` request could silently strip a
# truncation signal — making a sampled list look complete.
_ALWAYS_KEEP = ("phenopacket_id", "uri", "_meta")

# Outside ``full`` mode the inline ``excluded_features`` list is bounded to a
# sample so a carrier with a long confirmed-negative panel cannot blow the token
# budget. The count always survives in ``feature_counts``.
_EXCLUDED_SAMPLE_SIZE = DEFAULT_SAMPLE_SIZE
_EXCLUDED_FEATURES_NOTE = (
    "Showing the first {sample} of {total} EXCLUDED (confirmed-negative) features."
    " For the complete excluded list, re-call hnf1b_get_individual with"
    " response_mode='full'. feature_counts.excluded stays the true total."
)


def _matches_filters(individual: dict[str, Any], filters: dict[str, Any]) -> bool:
    """Return whether a shaped individual satisfies the active ``sex``/``has_variants``.

    Used to apply filters to an explicit ``ids`` batch so the filter is honored
    rather than silently ignored (the batch endpoint does not filter). Operates
    on the fully-shaped record (subject + variants present before projection).

    Args:
        individual: A shaped individual dict (subject + variants present).
        filters: Active filter dict, e.g. ``{"sex": "MALE", "has_variants": True}``.

    Returns:
        ``True`` when the record matches every active filter.
    """
    sex = filters.get("sex")
    if sex is not None and individual.get("subject", {}).get("sex") != sex:
        return False
    has_variants = filters.get("has_variants")
    if has_variants is not None:
        if bool(individual.get("variants")) != bool(has_variants):
            return False
    return True


def _project_individual(
    record: dict[str, Any], mode: str, fields: list[str] | None = None
) -> dict[str, Any]:
    """Project a shaped individual to the requested fields.

    Explicit *fields* are taken from the complete record, whatever *mode* would
    have left out: dropping something the caller named would read as "not
    recorded". Without *fields*, *mode* decides (``full`` keeps everything).

    Args:
        record: A shaped individual dict (output of :func:`_shape_individual`).
        mode: One of ``minimal``, ``compact``, ``standard``, ``full``.
        fields: Requested top-level field names, or ``None``.

    Returns:
        The projected record. ``phenopacket_id`` and ``uri`` are always kept.
    """
    # publication_refs exist only when the caller asked to have the publications
    # hoisted; dropping them would leave that list unconnected to the records.
    if fields:
        keep: set[str] = {*fields, *_ALWAYS_KEEP, "publication_refs"}
    else:
        allowed = _INDIVIDUAL_FIELDS_BY_MODE.get(mode)
        if allowed is None:  # full → identity
            return record
        keep = {*allowed, *_ALWAYS_KEEP, "publication_refs"}
    return {key: value for key, value in record.items() if key in keep}


def _field_report(
    fields: list[str] | None, *, omitted: set[str], refs_available: bool
) -> dict[str, Any]:
    """Return the meta entries that explain requested fields missing from a record.

    Args:
        fields: The caller's explicit field list.
        omitted: Fields the caller switched off with an ``include_*`` flag.
        refs_available: Whether ``publication_refs`` exists for this request.

    Returns:
        ``unknown_fields`` (plus ``available_fields``) and/or ``omitted_fields``,
        or an empty dict.
    """
    available = [f for f in INDIVIDUAL_FIELDS if refs_available or "_refs" not in f]
    report: dict[str, Any] = {}
    unknown = [f for f in fields or [] if f not in available]
    if unknown:
        report["unknown_fields"] = unknown
        report["available_fields"] = available
    switched_off = [f for f in fields or [] if f in omitted]
    if switched_off:
        report["omitted_fields"] = switched_off
    return report


def _missing_id_error() -> McpToolError:
    """Return the error for an upstream record that does not identify itself.

    Passing it on would present an empty shell as a curated record.
    """
    return McpToolError(
        "temporarily_unavailable", "the data API returned a record without an id"
    )


def _extract_variants(phenopacket: dict[str, Any]) -> list[dict[str, Any]]:
    """Walk interpretations and extract a compact variant list.

    Args:
        phenopacket: The phenopacket JSONB dict.

    Returns:
        A list of compact variant dicts with id, hgvs, classification, gene.
    """
    variants: list[dict[str, Any]] = []
    for interp in phenopacket.get("interpretations", []):
        diagnosis = interp.get("diagnosis", {})
        for gi in diagnosis.get("genomicInterpretations", []):
            vi = gi.get("variantInterpretation", {})
            vd = vi.get("variationDescriptor", {})
            if not vd:
                continue
            # Derive HGVS from expressions
            hgvs = ""
            for expr in vd.get("expressions", []):
                if "hgvs" in expr.get("syntax", ""):
                    hgvs = expr.get("value", "")
                    break
            # Derive gene symbol
            gene_ctx = vd.get("geneContext", {})
            gene = gene_ctx.get("symbol", gene_ctx.get("geneId", ""))
            # The ACMG class when assessed, else the interpretation status —
            # the same rule the backend applies to variant classifications.
            classification = vi.get("acmgPathogenicityClassification") or gi.get(
                "interpretationStatus", ""
            )
            variants.append(
                {
                    "id": vd.get("id", ""),
                    "hgvs": hgvs,
                    "classification": classification,
                    "gene": gene,
                }
            )
    return variants


def _extract_publications(phenopacket: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract publications from metaData.externalReferences (PMIDs only).

    Args:
        phenopacket: The phenopacket JSONB dict.

    Returns:
        A list of publication dicts each with pmid, recommended_citation,
        and date_confidence. Non-PMID references are skipped.
    """
    pubs: list[dict[str, Any]] = []
    meta = phenopacket.get("metaData", {})
    for ref in meta.get("externalReferences", []):
        ref_id: str = ref.get("id", "")
        if not ref_id.startswith("PMID:"):
            continue
        pmid = ref_id.removeprefix("PMID:")
        citation_info = build_citation({"pmid": pmid})
        pubs.append(
            {
                "pmid": pmid,
                **citation_info,
            }
        )
    return pubs


def _shape_individual(
    record: dict[str, Any],
    include_phenotypes: bool = True,
    include_variants: bool = True,
    include_measurements: bool = True,
    include_publications: bool = True,
) -> dict[str, Any]:
    """Shape a raw phenopacket API record into a compact individual dict.

    Deliberately excludes ``phenopacket["hnf1bCuration"]`` — this function
    builds ``out`` field-by-field rather than copying ``phenopacket``
    wholesale, so the block is dropped by omission rather than by an
    explicit filter. Made an explicit decision (curation data-model spec
    §4.8) rather than left as an accident of field-by-field shaping: the MCP
    surface is for public/external-agent consumption, ``full`` mode on
    ``GET /phenopackets/{id}/export`` already requires curator access for
    this exact block (Task 10), and curation provenance (who curated what,
    when, by what detection method) is not useful to an external agent
    querying case-level facts. Revisit only as a conscious contract change —
    see ``test_mcp_output_excludes_curation_metadata``.

    Args:
        record: Raw API record from /phenopackets/{id}.
        include_phenotypes: Whether to include phenotypic_features.
        include_variants: Whether to include variants.
        include_measurements: Whether to include measurements.
        include_publications: Whether to include publications.

    Returns:
        A compact individual dict.

    Raises:
        McpToolError: ``temporarily_unavailable`` when *record* has no id.
    """
    pp_id: str = record.get("phenopacket_id") or ""
    if not pp_id:
        raise _missing_id_error()
    phenopacket: dict[str, Any] = record.get("phenopacket", {})

    out: dict[str, Any] = {
        "phenopacket_id": pp_id,
        "subject": phenopacket.get("subject", {}),
        "diseases": phenopacket.get("diseases", []),
        "uri": f"hnf1b://individual/{pp_id}",
    }

    if include_phenotypes:
        raw_features = phenopacket.get("phenotypicFeatures", [])
        observed: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        for feat in raw_features:
            entry = {
                "id": feat.get("type", {}).get("id", ""),
                "label": feat.get("type", {}).get("label", ""),
            }
            if feat.get("excluded", False):
                excluded.append(entry)
            else:
                observed.append(entry)
        # Split observed vs excluded (confirmed-negative) features so a caller
        # pays for the bulky excluded set only when it wants it.
        # ``phenotypic_features`` is the observed set; ``excluded_features`` are
        # the excluded:true terms; ``feature_counts`` lets a caller gauge size.
        out["phenotypic_features"] = observed
        out["excluded_features"] = excluded
        out["feature_counts"] = {
            "observed": len(observed),
            "excluded": len(excluded),
        }

    if include_measurements:
        out["measurements"] = phenopacket.get("measurements", [])

    if include_variants:
        out["variants"] = _extract_variants(phenopacket)

    if include_publications:
        out["publications"] = _extract_publications(phenopacket)

    return out


async def _enrich_citations(
    client: ApiClient, individuals: list[dict[str, Any]]
) -> dict[str, Any]:
    """Give embedded publications the citation ``hnf1b_get_publications`` reports.

    A phenopacket holds bare PMIDs only, so without this step a record would tell
    the caller to paste an "unverified" citation although the paper is known.
    Best effort: a publication-cache hiccup must not fail the record fetch.

    Args:
        client: The API client.
        individuals: Shaped records; their ``publications`` are updated in place.

    Returns:
        Meta entries: a ``citation_note`` when the lookup failed, else empty.
    """
    if not any(ind.get("publications") for ind in individuals):
        return {}
    try:
        citation_map = await publications_service.build_pmid_citation_map(client)
    except McpToolError:
        return {
            "citation_note": (
                "publication details could not be loaded, so citations are bare"
                " PMIDs; retry, or use hnf1b_get_publications"
            )
        }
    for ind in individuals:
        for pub in ind.get("publications", []):
            pub.update(citation_map.get(pub.get("pmid", ""), {}))
    return {}


async def get_individual(
    client: ApiClient,
    phenopacket_id: str,
    include_phenotypes: bool = True,
    include_variants: bool = True,
    include_measurements: bool = True,
    include_publications: bool = True,
    response_mode: str = "compact",
    fields: list[str] | None = None,
) -> dict[str, Any]:
    """Fetch and shape a single individual record by phenopacket_id.

    Fetches from ``/phenopackets/{phenopacket_id}`` and returns a compact
    record. Raises McpToolError (not_found) if the record does not exist.

    Args:
        client: Authenticated ApiClient instance.
        phenopacket_id: The phenopacket identifier to look up.
        include_phenotypes: Include phenotypic_features in the output.
        include_variants: Include variants in the output.
        include_measurements: Include measurements in the output.
        include_publications: Include publications in the output.
        response_mode: One of ``minimal``, ``compact``, ``standard``, ``full``;
            controls how much of the shaped record is returned (full = all).
        fields: Optional explicit top-level field allow-list (e.g.
            ``["variants"]``); replaces the mode's field set. ``phenopacket_id``
            and ``uri`` are always retained; names that do not exist are listed
            in ``_meta.unknown_fields``.

    Returns:
        A plain dict with shaped individual data, projected to *response_mode*
        and *fields*.
    """
    try:
        record: dict[str, Any] = await client.get(
            build_path(PHENOPACKETS_BY_PHENOPACKET_ID, phenopacket_id=phenopacket_id)
        )
    except McpToolError as exc:
        # The shared client raises a generic, value-less not_found on 404. Re-raise
        # the rich form (field + offending id) to match get_variant, so callers
        # learn WHICH id was missing. Any other error propagates unchanged.
        if exc.code == "not_found":
            raise McpToolError(
                "not_found",
                f"individual '{phenopacket_id}' not found",
                field="phenopacket_id",
            ) from exc
        raise
    shaped = _shape_individual(
        record,
        include_phenotypes=include_phenotypes,
        include_variants=include_variants,
        include_measurements=include_measurements,
        include_publications=include_publications,
    )
    omitted = {f for f in INDIVIDUAL_FIELDS if f not in shaped}
    shaped = _project_individual(shaped, response_mode, fields)
    extra_meta = _field_report(fields, omitted=omitted, refs_available=False)
    extra_meta.update(await _enrich_citations(client, [shaped]))
    # Bound the inline excluded-feature list so a carrier with a long
    # confirmed-negative panel cannot blow the token budget. ``full`` keeps the
    # entire list; ``feature_counts.excluded`` is the authoritative total in every
    # mode, and a truncation signal (excluded_features_total / _returned /
    # _truncated / _note) is hoisted to _meta for run_tool to surface.
    excluded = shaped.get("excluded_features")
    if excluded is not None and response_mode != "full":
        shaped["excluded_features"], signal = sample_with_signal(
            excluded,
            len(excluded),
            key_prefix="excluded_features",
            note=_EXCLUDED_FEATURES_NOTE,
            sample_size=_EXCLUDED_SAMPLE_SIZE,
        )
        extra_meta.update(signal)
    if extra_meta:
        shaped["_meta"] = extra_meta
    return shaped


async def _fetch_batch(client: ApiClient, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch and shape records by id.

    Args:
        client: The API client.
        ids: Phenopacket ids; unknown ones are absent from the result.

    Returns:
        ``{phenopacket_id: shaped record}``.
    """
    unique = list(dict.fromkeys(ids))
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(unique), _BATCH_CHUNK):
        chunk = unique[start : start + _BATCH_CHUNK]
        # The batch endpoint answers a bare list [{phenopacket_id, phenopacket}].
        rows: list[dict[str, Any]] = await client.get(
            PHENOPACKETS_BATCH, params={"phenopacket_ids": ",".join(chunk)}
        )
        for row in rows:
            shaped = _shape_individual(row)
            found[shaped["phenopacket_id"]] = shaped
    return found


async def _fetch_stub_page(
    client: ApiClient, filters: dict[str, Any], page: int, size: int
) -> tuple[list[dict[str, Any]], int]:
    """Fetch one page of id-only stubs.

    Asks the search endpoint for ids only. A backend that does not know that mode
    answers without a record total (or refuses the page size); the list endpoint
    then serves the same page, at the price of transferring full documents.

    Args:
        client: The API client.
        filters: Active ``sex``/``has_variants`` filters.
        page: 1-based page number.
        size: Page size.

    Returns:
        The stubs and the total number of matching records.
    """
    window: dict[str, Any] = {"page[number]": page, "page[size]": size}
    page_meta: dict[str, Any] = {}
    resp: dict[str, Any] = {}
    try:
        resp = await client.get(
            PHENOPACKETS_SEARCH, params={**window, "ids_only": True, **filters}
        )
        page_meta = (resp.get("meta") or {}).get("page") or {}
    except McpToolError as exc:
        if exc.code != "invalid_input":
            raise
    if "totalRecords" not in page_meta:
        resp = await client.get(PHENOPACKETS, params={**window, **_as_list(filters)})
        page_meta = resp["meta"]["page"]
    stubs = []
    for item in resp["data"]:
        pp_id = item.get("id")
        if not pp_id:
            raise _missing_id_error()
        stubs.append({"phenopacket_id": pp_id, "uri": f"hnf1b://individual/{pp_id}"})
    return stubs, int(page_meta["totalRecords"])


async def _fetch_record_page(
    client: ApiClient, filters: dict[str, Any], page: int, size: int
) -> tuple[list[dict[str, Any]], int]:
    """Fetch one page of complete, shaped records.

    The list endpoint returns the whole published document of each record, so
    there is nothing left to fetch per record.

    Args:
        client: The API client.
        filters: Active ``sex``/``has_variants`` filters.
        page: 1-based page number.
        size: Page size.

    Returns:
        The shaped records and the total number of matching records.
    """
    resp: dict[str, Any] = await client.get(
        PHENOPACKETS,
        params={"page[number]": page, "page[size]": size, **_as_list(filters)},
    )
    records = [
        _shape_individual({"phenopacket_id": item.get("id"), "phenopacket": item})
        for item in resp["data"]
    ]
    return records, int(resp["meta"]["page"]["totalRecords"])


def _as_list(filters: dict[str, Any]) -> dict[str, Any]:
    """Spell filters the way the list endpoint expects them."""
    return {f"filter[{key}]": value for key, value in filters.items()}


def _fit_records(
    result: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    offset: int,
    total: int,
    response_mode: str,
    publications: list[dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Put as many records into *result* as the mode's budget allows.

    Args:
        result: The payload without its records.
        records: Projected records of the window, in order.
        offset: 0-based index of the first record.
        total: Number of records in the whole list.
        response_mode: Response mode whose character budget applies.
        publications: For ``dedupe_publications``: the publications of each
            record by PMID. Each record then also pays for the publications it is
            the first to cite, and only those of the kept records are returned.

    Returns:
        The complete payload with paging keys, and ``_dropped`` when trimmed. At
        least one record is kept, so paging always makes progress.
    """
    count = len(records)
    result = {**result, "individuals": [], **page_info(offset, count, count, total)}
    costs = [json_size(record) for record in records]
    if publications is not None:
        result["publications"] = []
        seen: set[str] = set()
        for index, cited in enumerate(publications):
            for pmid, pub in cited.items():
                if pmid not in seen:
                    seen.add(pmid)
                    costs[index] += json_size(pub) + SEPARATOR_SIZE
    available = char_budget(response_mode) - ENVELOPE_RESERVE - json_size(result)
    kept = fit_prefix(costs, available, keep_min=1)

    result["individuals"] = records[:kept]
    if publications is not None:
        hoisted: dict[str, dict[str, Any]] = {}
        for cited in publications[:kept]:
            hoisted.update(cited)
        result["publications"] = list(hoisted.values())
    if kept < count:
        result.update(page_info(offset, kept, kept, total))
        result["_dropped"] = {
            "dropped_records": count - kept,
            "reason": "max_response_chars",
        }
    return result


async def get_individuals(
    client: ApiClient,
    ids: list[str] | None = None,
    filters: dict[str, Any] | None = None,
    page_size: int = 25,
    offset: int = 0,
    expand: bool = False,
    dedupe_publications: bool = False,
    response_mode: str = "compact",
    fields: list[str] | None = None,
) -> dict[str, Any]:
    """Retrieve a list of individuals, either by IDs (batch) or filtered list.

    With ``ids`` the batch endpoint is used. Otherwise the matching individuals
    are listed: as id-only stubs, or with their content when ``expand=True`` or
    when *fields* / *dedupe_publications* ask for content.

    Args:
        client: Authenticated ApiClient instance.
        ids: Optional list of up to :data:`MAX_IDS` phenopacket IDs. Results are
            returned in this exact order (the batch endpoint's own order is not
            preserved), so a caller may correlate by position.
        filters: Optional ``sex`` / ``has_variants`` filters.
        page_size: Number of results per page (listing only), capped at
            :data:`MAX_STUB_PAGE_SIZE` stubs or :data:`MAX_RECORD_PAGE_SIZE`
            records.
        offset: 0-based index of the first record to return.
        expand: When listing, return the records' content instead of stubs.
        dedupe_publications: Hoist unique publications to a top-level list
            and replace per-record publications with publication_refs.
        response_mode: One of ``minimal``, ``compact``, ``standard``, ``full``;
            projects each returned record to a progressively smaller field set
            AND enforces the mode's char budget (the list is trimmed to fit, with
            a ``_dropped`` signal and ``next_offset`` pointing at the first
            record that did not fit).
        fields: Optional explicit top-level field allow-list applied to every
            record; replaces the mode's field set.

    Returns:
        A plain dict with keys: individuals, total, page_size, offset, returned,
        has_more, next_offset (plus ``requested``/``not_found`` for batch ``ids``
        requests, and ``publications`` when dedupe_publications=True).

    Raises:
        McpToolError: ``invalid_input`` for a bad window or too many ids.
    """
    filters = filters or {}
    wants_content = bool(dedupe_publications) or any(
        f in INDIVIDUAL_FIELDS and f not in _ALWAYS_KEEP for f in fields or []
    )
    stubs_only = ids is None and not expand and not wants_content
    size = check_window(
        offset, page_size, MAX_STUB_PAGE_SIZE if stubs_only else MAX_RECORD_PAGE_SIZE
    )
    extra_meta: dict[str, Any] = {}
    coverage: dict[str, Any] = {}

    if ids is not None:
        if len(ids) > MAX_IDS:
            raise McpToolError(
                "invalid_input",
                f"ids accepts at most {MAX_IDS} ids per call, got {len(ids)}",
                argument="ids",
                hint="split the list over several calls",
            )
        ids = [i.strip() for i in ids]
        by_id = await _fetch_batch(client, ids)
        # Re-emit in the caller's order: the batch endpoint returns its own, which
        # would be silently wrong for a caller correlating by position.
        found = [by_id[i] for i in ids if i in by_id]
        # Ids the endpoint did not return, computed BEFORE filtering: not_found
        # means "absent", not "filtered out".
        coverage = {
            "requested": len(ids),
            "not_found": [i for i in ids if i not in by_id],
        }
        # The batch endpoint does not filter, so do it here rather than silently
        # returning an unfiltered set.
        found = [ind for ind in found if _matches_filters(ind, filters)]
        total = len(found)
        # Copies: an id given twice yields the same record object twice.
        records = [dict(ind) for ind in found[offset:]]
    elif stubs_only:
        # No more stubs than this can fit the answer, so do not load more.
        fetch = min(size, char_budget(response_mode) // _MIN_STUB_CHARS)
        records, total = await fetch_window(
            lambda page: _fetch_stub_page(client, filters, page, fetch), offset, fetch
        )
        extra_meta["stub_note"] = (
            "Only ids are listed. Pass expand=true, or the ids to"
            " hnf1b_get_individuals(ids=[...]), for record content."
        )
    else:
        records, total = await fetch_window(
            lambda page: _fetch_record_page(client, filters, page, size), offset, size
        )

    publications: list[dict[str, dict[str, Any]]] | None = None
    if not stubs_only:
        extra_meta.update(
            _field_report(fields, omitted=set(), refs_available=dedupe_publications)
        )
        if dedupe_publications:
            extra_meta.update(await _enrich_citations(client, records))
            publications = []
            for ind in records:
                cited = {pub["pmid"]: pub for pub in ind.pop("publications")}
                ind["publication_refs"] = list(cited)
                publications.append(cited)
        records = [_project_individual(ind, response_mode, fields) for ind in records]
        if not dedupe_publications:
            extra_meta.update(await _enrich_citations(client, records))

    result = _fit_records(
        {"total": total, "page_size": size, **coverage},
        records,
        offset=offset,
        total=total,
        response_mode=response_mode,
        publications=publications,
    )
    # Echo active filters so a filtered cohort is self-describing.
    if filters:
        extra_meta["applied_filters"] = dict(filters)
    if extra_meta:
        result["_meta"] = extra_meta
    return result
