"""PMCID resolution and open-access full-text fetching for publications.

This module pairs pure, fixture-tested parsers for the external services we
rely on (the NCBI PMC ID converter, PubTator3 BioC, EuropePMC search core, and
EuropePMC JATS ``fullTextXML``) with thin asynchronous I/O wrappers that drive
those parsers over an injected :class:`aiohttp.ClientSession`.

License normalization is intentionally *not* handled here: the parsers return
raw license strings exactly as the upstream service reports them, and the
caller (``coverage.py``) maps them onto the canonical taxonomy.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

import aiohttp
from lxml import etree  # type: ignore[import-untyped]

from app.publications.fulltext.types import (
    BIOC_SECTION_MAP,
    FullTextResult,
    RawSection,
    UpstreamFetchError,
)

# --- JATS section heuristics ----------------------------------------------

#: Ordered substring heuristics mapping a JATS section title (lower-cased) or
#: ``sec-type`` onto a canonical section label. The first match wins, so more
#: specific markers should precede broader ones.
_JATS_TITLE_HEURISTICS: tuple[tuple[str, str], ...] = (
    ("introduc", "intro"),
    ("background", "intro"),
    ("case presentation", "results"),
    ("case report", "results"),
    ("method", "methods"),
    ("result", "results"),
    ("discus", "discussion"),
    ("conclus", "conclusion"),
)


# --- Pure parsers ----------------------------------------------------------


def parse_idconv(data: dict) -> dict[str, str | None]:
    """Parse an NCBI PMC ID-converter JSON payload into a PMID -> PMCID map.

    Args:
        data: Decoded JSON from the PMC ID converter. The ``"records"`` list
            holds one record per requested id, each carrying a ``"pmid"``
            (int or str) and, when resolvable, a ``"pmcid"``. Records flagged
            with ``"status": "error"`` (or missing a ``pmcid``) are unresolved.

    Returns:
        A mapping from bare digit PMID string to the resolved PMCID, or
        ``None`` when the PMID has no open-access PMC record.
    """
    out: dict[str, str | None] = {}
    for record in data.get("records", []):
        pmid = record.get("pmid")
        if pmid is None:
            continue
        bare = str(pmid)
        if record.get("status") == "error":
            out[bare] = None
            continue
        out[bare] = record.get("pmcid") or None
    return out


def parse_bioc(data: dict) -> FullTextResult:
    """Parse a PubTator3 BioC JSON payload into a :class:`FullTextResult`.

    Passages whose ``infons.section_type`` is absent from
    :data:`~app.publications.fulltext.types.BIOC_SECTION_MAP` are dropped
    (this removes references, supplements, and figure passages). The
    ``license`` and ``is_open_access`` fields are left unset here and are
    filled in by the caller from the EuropePMC core record.

    Args:
        data: Decoded BioC JSON. The single document lives at
            ``data["PubTator3"][0]``.

    Returns:
        A :class:`FullTextResult` whose ``sections`` preserve document order,
        with a 0-based ``order`` assigned over the *kept* passages only.
    """
    doc = data["PubTator3"][0]
    pmid_raw, pmcid = _bioc_ids(doc)

    sections: list[RawSection] = []
    order = 0
    for passage in doc.get("passages", []):
        infons = passage.get("infons") or {}
        section_type = (infons.get("section_type") or "").upper()
        canonical = BIOC_SECTION_MAP.get(section_type)
        if canonical is None:
            continue
        text = passage.get("text") or ""
        if not text:
            continue
        sections.append(RawSection(section=canonical, text=text, order=order))
        order += 1

    return FullTextResult(
        pmid=f"PMID:{pmid_raw}",
        pmcid=pmcid,
        license=None,
        is_open_access=False,
        sections=tuple(sections),
        source="pubtator_full_bioc",
    )


def _bioc_ids(doc: dict) -> tuple[str, str | None]:
    """Derive the bare PMID and PMCID from a BioC document.

    Prefers the explicit ``pmid``/``pmcid`` fields and falls back to splitting
    the composite ``_id`` (formatted like ``"32574212|PMC7310724"``).

    Args:
        doc: The BioC document object.

    Returns:
        A ``(bare_pmid, pmcid_or_none)`` tuple.
    """
    pmid = doc.get("pmid")
    pmcid = doc.get("pmcid")
    composite = doc.get("_id") or ""
    parts = composite.split("|")
    if pmid is None and parts and parts[0]:
        pmid = parts[0]
    if not pmcid and len(parts) > 1 and parts[1]:
        pmcid = parts[1]
    bare = str(pmid) if pmid is not None else ""
    return bare, (pmcid or None)


def parse_europepmc_core(data: dict) -> tuple[bool, str | None] | None:
    """Parse an EuropePMC search ``core`` result into OA + raw license.

    Args:
        data: Decoded EuropePMC search JSON. The first hit (if any) is at
            ``data["resultList"]["result"][0]``.

    Returns:
        A ``(is_open_access, raw_license)`` tuple. ``is_open_access`` is
        ``True`` only when the record's ``isOpenAccess`` equals ``"Y"``.
        ``raw_license`` is the upstream string verbatim (e.g. ``"cc by"``) or
        ``None``. The whole result is ``None`` when there is no record or the
        record does not say whether it is open access: that is a gap in the
        answer, not a statement about the rights.
    """
    results = data.get("resultList", {}).get("result", [])
    if not results or results[0].get("isOpenAccess") not in ("Y", "N"):
        return None
    result = results[0]
    is_open_access = result.get("isOpenAccess") == "Y"
    raw_license = result.get("license")
    return (is_open_access, raw_license)


def parse_jats(xml: bytes | str) -> tuple[RawSection, ...]:
    """Best-effort parse of EuropePMC JATS ``fullTextXML`` into sections.

    This never raises on malformed or incomplete documents: anything
    unparseable yields an empty tuple. Body ``<sec>`` nodes are mapped onto
    canonical labels via their ``sec-type`` or ``<title>`` text. A subsection
    without a recognised label of its own ("Results > Renal phenotype")
    inherits the label of its parent. ``<table-wrap>`` captions are emitted as
    ``"table"`` sections. Reference lists and back matter are skipped.

    Args:
        xml: The raw JATS document as bytes or text.

    Returns:
        Ordered :class:`RawSection` objects in document order, or an empty
        tuple when nothing parseable is found.
    """
    root = _parse_xml(xml)
    body = root.find(".//body") if root is not None else None
    if body is None:
        return ()
    return tuple(
        RawSection(section=label, text=text, order=order)
        for order, (label, text) in enumerate(_walk_jats(body, None))
    )


def _walk_jats(
    node: etree._Element, inherited: str | None
) -> Iterator[tuple[str, str]]:
    """Yield ``(label, text)`` for the sections and tables below *node*.

    Args:
        node: The element whose children are visited.
        inherited: The label of the closest labelled ancestor section.

    Yields:
        Non-empty sections and table captions in document order.
    """
    for child in node:
        # Comments and processing instructions have a callable tag, not a name.
        if not isinstance(child.tag, str):
            continue
        tag = etree.QName(child).localname
        label = inherited
        if tag == "sec":
            label = _jats_section_label(child) or inherited
            text = _jats_sec_text(child)
            if label is not None and text:
                yield label, text
        elif tag == "table-wrap":
            text = _jats_table_text(child)
            if text:
                yield "table", text
            continue
        yield from _walk_jats(child, label)


def _parse_xml(xml: bytes | str) -> etree._Element | None:
    """Parse XML defensively, returning ``None`` on any failure.

    Args:
        xml: The raw document as bytes or text.

    Returns:
        The root element, or ``None`` if parsing failed or produced no tree.
    """
    try:
        if isinstance(xml, str):
            xml = xml.encode("utf-8")
        parser = etree.XMLParser(recover=True, resolve_entities=False)
        root = etree.fromstring(xml, parser=parser)
    except (etree.XMLSyntaxError, ValueError):
        return None
    return root


def _jats_section_label(sec: etree._Element) -> str | None:
    """Map a JATS ``<sec>`` onto a canonical section label.

    Args:
        sec: The ``<sec>`` element.

    Returns:
        A canonical section label, or ``None`` if the section is unrecognized.
    """
    candidates = []
    sec_type = sec.get("sec-type")
    if sec_type:
        candidates.append(sec_type.lower())
    title = sec.find("title")
    if title is not None:
        candidates.append(_node_text(title).lower())
    for candidate in candidates:
        for marker, label in _JATS_TITLE_HEURISTICS:
            if marker in candidate:
                return label
    return None


def _jats_sec_text(sec: etree._Element) -> str:
    """Join the paragraph text directly under a JATS ``<sec>``.

    Args:
        sec: The ``<sec>`` element.

    Returns:
        The concatenated ``<p>`` text, stripped; empty when no paragraphs.
    """
    parts = []
    for para in sec.findall("p"):
        parts.append(_node_text(para))
    return " ".join(part.strip() for part in parts if part.strip()).strip()


def _node_text(node: etree._Element) -> str:
    """Return all text below *node* without comments and instructions.

    Args:
        node: The element to read.

    Returns:
        The concatenated text nodes. ``itertext`` would also return the
        content of comments and processing instructions.
    """
    return "".join(node.xpath(".//text()"))


def _jats_table_text(table_wrap: etree._Element) -> str:
    """Collect label and caption text from a JATS ``<table-wrap>``.

    Args:
        table_wrap: The ``<table-wrap>`` element.

    Returns:
        The joined label/caption text, stripped; empty when neither exists.
    """
    parts = []
    label = table_wrap.find("label")
    if label is not None:
        parts.append(_node_text(label))
    caption = table_wrap.find("caption")
    if caption is not None:
        parts.append(_node_text(caption))
    return " ".join(part.strip() for part in parts if part.strip()).strip()


# --- Async I/O wrappers ----------------------------------------------------


async def _read_json(resp, service: str) -> dict:
    """Decode a JSON object body or raise :class:`UpstreamFetchError`.

    Args:
        resp: The aiohttp response.
        service: Service name used in the error message.

    Returns:
        The decoded JSON object.

    Raises:
        UpstreamFetchError: When the body is not a JSON object.
    """
    try:
        data = await resp.json()
    except (aiohttp.ContentTypeError, ValueError) as exc:
        raise UpstreamFetchError(f"{service} did not return JSON") from exc
    if not isinstance(data, dict):
        raise UpstreamFetchError(f"{service} returned an unexpected JSON shape")
    return data


def _is_transient(status: int) -> bool:
    """Return whether an HTTP *status* says nothing about the content."""
    return status in (408, 429) or status >= 500


async def resolve_pmcids(
    pmids: Iterable[str],
    *,
    session,
    base_url: str,
    tool: str,
    email: str,
    batch_size: int = 200,
    timeout: float = 30.0,
) -> dict[str, str | None]:
    """Resolve bare PMIDs to PMCIDs via the NCBI PMC ID converter.

    PMIDs are requested in batches and the per-batch results are merged.

    Args:
        pmids: Bare digit PMID strings to resolve.
        session: An injected :class:`aiohttp.ClientSession`.
        base_url: The ID-converter endpoint URL.
        tool: The ``tool`` query parameter (NCBI etiquette).
        email: The ``email`` query parameter (NCBI etiquette).
        batch_size: Maximum number of ids per request.
        timeout: Per-request timeout in seconds.

    Returns:
        A merged mapping from bare PMID to PMCID (or ``None`` when unresolved).

    Raises:
        UpstreamFetchError: When the converter does not answer the request or
            leaves out an id.
    """
    ids = [str(pmid) for pmid in pmids]
    out: dict[str, str | None] = {}
    for start in range(0, len(ids), batch_size):
        batch = ids[start : start + batch_size]
        params = {
            "ids": ",".join(batch),
            "format": "json",
            "tool": tool,
            "email": email,
        }
        async with session.get(base_url, params=params, timeout=timeout) as resp:
            if resp.status != 200:
                raise UpstreamFetchError(f"idconv returned HTTP {resp.status}")
            data = await _read_json(resp, "idconv")
        try:
            resolved = parse_idconv(data)
        except (TypeError, AttributeError) as exc:
            raise UpstreamFetchError("idconv returned unreadable records") from exc
        # The converter answers every id, with an error record if it is not in
        # PMC. A missing record is therefore not a "no PMCID" answer.
        if missing := set(batch) - resolved.keys():
            raise UpstreamFetchError(f"idconv left out {len(missing)} ids")
        out.update(resolved)
    return out


async def fetch_bioc(
    pmid: str,
    *,
    session,
    base_url: str,
    timeout: float = 60.0,
) -> FullTextResult | None:
    """Fetch and parse full-text BioC for a single PMID.

    Args:
        pmid: PMID in either ``"PMID:NNNNN"`` or bare digit form.
        session: An injected :class:`aiohttp.ClientSession`.
        base_url: The PubTator3 BioC endpoint URL.
        timeout: Request timeout in seconds.

    Returns:
        A :class:`FullTextResult`, or ``None`` when PubTator3 has no document
        for the PMID (it answers 400) or the document has no usable sections.

    Raises:
        UpstreamFetchError: When PubTator3 is unavailable or rate limits.
    """
    digits = str(pmid).replace("PMID:", "")
    params = {"pmids": digits, "full": "true"}
    async with session.get(base_url, params=params, timeout=timeout) as resp:
        if _is_transient(resp.status):
            raise UpstreamFetchError(f"PubTator3 returned HTTP {resp.status}")
        if resp.status != 200:
            return None
        data = await _read_json(resp, "PubTator3")
    if "PubTator3" not in data:
        raise UpstreamFetchError("PubTator3 returned no document list")
    try:
        result = parse_bioc(data)
    except (KeyError, IndexError, TypeError, AttributeError):
        return None
    if not result.sections:
        return None
    return result


async def fetch_europepmc_core(
    pmid: str,
    *,
    session,
    base_url: str,
    timeout: float = 30.0,
) -> tuple[bool, str | None] | None:
    """Fetch the EuropePMC ``core`` record for a PMID and parse OA + license.

    Args:
        pmid: PMID in either ``"PMID:NNNNN"`` or bare digit form.
        session: An injected :class:`aiohttp.ClientSession`.
        base_url: The EuropePMC REST base URL (``/search`` is appended).
        timeout: Request timeout in seconds.

    Returns:
        A ``(is_open_access, raw_license)`` tuple; ``None`` when EuropePMC has
        no usable record for the PMID.

    Raises:
        UpstreamFetchError: When EuropePMC does not answer the search.
    """
    digits = str(pmid).replace("PMID:", "")
    params = {
        "query": f"ext_id:{digits} AND src:MED",
        "resultType": "core",
        "format": "json",
    }
    url = f"{base_url}/search"
    async with session.get(url, params=params, timeout=timeout) as resp:
        if resp.status != 200:
            raise UpstreamFetchError(f"EuropePMC search returned HTTP {resp.status}")
        data = await _read_json(resp, "EuropePMC search")
    try:
        return parse_europepmc_core({"resultList": data["resultList"]})
    except (KeyError, TypeError, AttributeError) as exc:
        raise UpstreamFetchError("EuropePMC search returned no result list") from exc


async def fetch_jats(
    pmcid: str,
    *,
    session,
    base_url: str,
    timeout: float = 30.0,
) -> tuple[RawSection, ...]:
    """Fetch and parse EuropePMC JATS ``fullTextXML`` for an open-access record.

    Args:
        pmcid: The PMCID, e.g. ``"PMC6385394"``.
        session: An injected :class:`aiohttp.ClientSession`.
        base_url: The EuropePMC REST base URL.
        timeout: Request timeout in seconds.

    Returns:
        Ordered :class:`RawSection` objects, or an empty tuple when EuropePMC
        has no full text for the record.

    Raises:
        UpstreamFetchError: When EuropePMC does not answer the request.
    """
    # The path has no source segment: ``/PMC/PMC6385394/fullTextXML`` is a 404.
    url = f"{base_url}/{pmcid}/fullTextXML"
    async with session.get(url, timeout=timeout) as resp:
        if resp.status == 404:
            return ()
        if resp.status != 200:
            raise UpstreamFetchError(f"EuropePMC JATS returned HTTP {resp.status}")
        xml = await resp.read()
    return parse_jats(xml)
