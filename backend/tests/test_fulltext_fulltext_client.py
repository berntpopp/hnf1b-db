from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.publications.fulltext.fulltext_client import (
    fetch_bioc,
    fetch_europepmc_core,
    fetch_jats,
    parse_bioc,
    parse_europepmc_core,
    parse_idconv,
    parse_jats,
    resolve_pmcids,
)
from app.publications.fulltext.types import SECTION_ORDER, UpstreamFetchError

FIX = Path(__file__).parent / "fixtures" / "publications"


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def test_parse_idconv_maps_pmids_to_pmcids_with_error_as_none():
    data = _load("idconv_batch.json")
    result = parse_idconv(data)
    assert result["32574212"] == "PMC7310724"
    assert result["30791938"] == "PMC6385394"
    # status == "error" record resolves to None
    assert result["10484768"] is None
    # keys are bare digit strings
    assert all(k.isdigit() for k in result)


def test_parse_bioc_pmid_pmcid_and_sections():
    data = _load("pubtator_bioc_32574212.json")
    result = parse_bioc(data)
    assert result.pmid == "PMID:32574212"
    assert result.pmcid == "PMC7310724"
    assert result.source == "pubtator_full_bioc"
    # license/OA are NOT filled by this parser (caller does it)
    assert result.license is None
    assert result.is_open_access is False
    assert len(result.sections) > 0


def test_parse_bioc_only_canonical_sections_in_order():
    data = _load("pubtator_bioc_32574212.json")
    result = parse_bioc(data)
    labels = {s.section for s in result.sections}
    # No section outside the canonical taxonomy (REF/SUPPL/FIG dropped)
    assert labels.issubset(set(SECTION_ORDER))
    # The expected canonical sections are present
    assert "title" in labels
    assert "abstract" in labels
    assert "methods" in labels
    assert "results" in labels
    assert "discussion" in labels
    assert "table" in labels
    # order is a dense 0-based sequence over kept passages
    orders = [s.order for s in result.sections]
    assert orders == list(range(len(result.sections)))
    # no empty-text section survived
    assert all(s.text for s in result.sections)


def test_parse_europepmc_core_open_access_and_raw_license():
    data = _load("europepmc_core_32574212.json")
    is_oa, raw_license = parse_europepmc_core(data)
    assert is_oa is True
    assert raw_license == "cc by"


def test_parse_europepmc_core_empty_result_list():
    """No record says nothing about the rights, unlike "not open access"."""
    assert parse_europepmc_core({"resultList": {"result": []}}) is None
    no_flag = {"resultList": {"result": [{"license": "cc by"}]}}
    assert parse_europepmc_core(no_flag) is None
    closed = {"resultList": {"result": [{"isOpenAccess": "N"}]}}
    assert parse_europepmc_core(closed) == (False, None)


def test_parse_jats_intro_section():
    xml = (
        "<article><body>"
        "<sec sec-type='intro'><title>Introduction</title>"
        "<p>HNF1B is a transcription factor.</p>"
        "<p>It causes renal cysts and diabetes.</p>"
        "</sec>"
        "<ref-list><ref><p>should be ignored</p></ref></ref-list>"
        "</body></article>"
    )
    sections = parse_jats(xml)
    assert len(sections) == 1
    assert sections[0].section == "intro"
    assert "transcription factor" in sections[0].text
    assert sections[0].order == 0


def test_parse_jats_title_heuristic_when_no_sec_type():
    xml = (
        "<article><body>"
        "<sec><title>Materials and Methods</title>"
        "<p>We sequenced 31 patients.</p></sec>"
        "<sec><title>Acknowledgements</title>"
        "<p>Thanks to everyone.</p></sec>"
        "</body></article>"
    )
    sections = parse_jats(xml)
    assert [s.section for s in sections] == ["methods"]


def test_parse_jats_table_wrap_emits_table_section():
    xml = (
        "<article><body>"
        "<table-wrap><label>Table 1</label>"
        "<caption><p>Variant summary.</p></caption></table-wrap>"
        "</body></article>"
    )
    sections = parse_jats(xml)
    assert len(sections) == 1
    assert sections[0].section == "table"
    assert "Table 1" in sections[0].text


def test_parse_jats_unparseable_returns_empty_tuple():
    assert parse_jats("not xml at all <<<") == ()
    assert parse_jats("<article><front>no body</front></article>") == ()


def test_parse_jats_subsections_inherit_the_parent_label():
    """Text below "Results > Renal phenotype" was dropped."""
    xml = (
        "<article><body><sec><title>Results</title>"
        "<p>Overview.</p>"
        "<sec><title>Renal phenotype</title><p>Cysts in 20 patients.</p></sec>"
        "<sec><title>Methods of review</title><p>Two readers.</p></sec>"
        "</sec></body></article>"
    )
    assert [(s.section, s.text) for s in parse_jats(xml)] == [
        ("results", "Overview."),
        ("results", "Cysts in 20 patients."),
        ("methods", "Two readers."),
    ]


def test_parse_jats_survives_comments_and_processing_instructions():
    """A processing instruction raised, and its content leaked into the text."""
    xml = (
        "<article><body><?page 1?><!-- note --><sec>"
        "<title><italic>HNF1B</italic> results</title>"
        "<p>Cysts<?anchor x?> were <!-- hidden -->found.</p></sec></body></article>"
    )
    assert [(s.section, s.text) for s in parse_jats(xml)] == [
        ("results", "Cysts were found.")
    ]


def test_parse_jats_case_report_headings():
    """The headings of a case report are its introduction and its findings."""
    xml = (
        "<article><body>"
        "<sec><title>Background</title><p>HNF1B disease varies.</p></sec>"
        "<sec><title>Case presentation</title><p>A girl with cysts.</p></sec>"
        "</body></article>"
    )
    assert [s.section for s in parse_jats(xml)] == ["intro", "results"]


class _Session:
    """Session whose only answer is *body* with *status*."""

    def __init__(self, body, status=200):
        self.body, self.status = body, status
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return json.loads(self.body)

    async def read(self):
        return self.body.encode()


_CALLS = {
    "bioc": lambda s: fetch_bioc("1", session=s, base_url="https://x.test"),
    "core": lambda s: fetch_europepmc_core("1", session=s, base_url="https://x.test"),
    "jats": lambda s: fetch_jats("PMC1", session=s, base_url="https://x.test"),
    "idconv": lambda s: resolve_pmcids(
        ["1"], session=s, base_url="https://x.test", tool="t", email="e"
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", _CALLS)
@pytest.mark.parametrize("status", [429, 500, 503])
async def test_upstream_trouble_raises(name, status):
    """Trouble must be distinguishable from "there is no full text"."""
    with pytest.raises(UpstreamFetchError):
        await _CALLS[name](_Session("{}", status))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["bioc", "core", "idconv"])
async def test_non_json_answer_raises(name):
    """A proxy error page with HTTP 200 is not an answer."""
    with pytest.raises(UpstreamFetchError):
        await _CALLS[name](_Session("<html>maintenance</html>"))


@pytest.mark.asyncio
async def test_absent_content_is_an_answer():
    """PubTator3 says 400 and Europe PMC an empty list for unknown PMIDs."""
    unknown = _Session('{"detail":"Could not retrieve publications"}', 400)
    assert await _CALLS["bioc"](unknown) is None
    empty = _Session('{"resultList": {"result": []}}')
    assert await _CALLS["core"](empty) is None
    assert await _CALLS["jats"](_Session("", 404)) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ['{"records": []}', '{"records": ["x"]}', "{}"])
async def test_id_left_out_by_idconv_raises(body):
    """The converter sends an error record for a PMID that is not in PMC."""
    with pytest.raises(UpstreamFetchError):
        await _CALLS["idconv"](_Session(body))


@pytest.mark.asyncio
async def test_jats_url_has_no_source_segment():
    """Europe PMC answers 404 for ``/PMC/PMC1/fullTextXML``."""
    session = _Session("<article><body/></article>")
    await _CALLS["jats"](session)
    assert session.urls == ["https://x.test/PMC1/fullTextXML"]
