"""Tests for the publication sync: planning, upstream failures, repair, routes.

The fake session below answers in the shapes that NCBI, PubTator3 and Europe PMC
really use, so the clients, the orchestration and the database writes all run.
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest
from sqlalchemy import text

from app import database
from app.api.admin import sync_service, task_state
from app.api.admin.task_state import (
    SyncTaskStore,
    TaskKind,
    TaskStatus,
    get_sync_task_store,
)
from app.core.retry import RetryConfig
from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.publications import sync
from app.publications.service import (
    PubMedAPIError,
    PubMedNotFoundError,
    get_publication_metadata,
)
from app.publications.sync import plan_publication_sync, run_publication_sync
from app.services.rate_limiter import RateLimiter

SERVICES = {
    "esummary": "esummary.fcgi",
    "efetch": "efetch.fcgi",
    "pubtator": "pubtator3-api",
    "europepmc": "europepmc/webservices",
    "idconv": "idconv",
}


class _Response:
    def __init__(self, body: str, status: int = 200):
        self.body, self.status, self.headers = body, status, {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return json.loads(self.body)

    async def text(self):
        return self.body

    async def read(self):
        return self.body.encode()


class _Upstreams:
    """All external services of the publication sync, each with a switch."""

    def __init__(self):
        self.down: set[str] = set()
        self.records: dict[str, dict] = {}
        self.calls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def close(self):
        return None

    def post(self, url, *, data, timeout=None):
        return self._answer(url, data["id"])

    def get(self, url, *, params=None, timeout=None):
        params = params or {}
        pmid = params.get("id") or params.get("pmids") or params.get("ids")
        if pmid is None:
            pmid = re.search(r"\d+", params["query"]).group()
        return self._answer(url, pmid)

    def _answer(self, url, pmid):
        name = next(n for n, part in SERVICES.items() if part in url)
        self.calls.append(name)
        if name in self.down:
            return _Response("Service Unavailable", 503)
        return getattr(self, f"_{name}")(pmid)

    def _esummary(self, pmid):
        record = self.records.get(
            pmid,
            {
                "uid": pmid,
                "title": f"Title {pmid}",
                "pubdate": "2019 Feb 21",
                "fulljournalname": "Kidney journal",
                "authors": [{"name": "Pinon M"}],
                "articleids": [{"idtype": "doi", "value": f"10.1/{pmid}"}],
            },
        )
        return _Response(json.dumps({"result": {"uids": [pmid], pmid: record}}))

    def _efetch(self, pmid):
        return _Response(
            "<PubmedArticleSet><PubmedArticle><MedlineCitation>"
            f"<PMID>{pmid}</PMID><Article><Abstract><AbstractText>Abstract {pmid}"
            "</AbstractText></Abstract></Article></MedlineCitation>"
            "</PubmedArticle></PubmedArticleSet>"
        )

    def _pubtator(self, pmid):
        passage = {"infons": {"section_type": "RESULTS"}, "text": f"Results {pmid}"}
        document = {"pmid": int(pmid), "pmcid": f"PMC{pmid}", "passages": [passage]}
        return _Response(json.dumps({"PubTator3": [document]}))

    def _europepmc(self, pmid):
        hit = {"isOpenAccess": "Y", "license": "cc by"}
        return _Response(json.dumps({"resultList": {"result": [hit]}}))

    def _idconv(self, pmid):
        return _Response(json.dumps({"records": []}))


@pytest.fixture
def upstreams(monkeypatch):
    """Replace the network and all waiting."""
    fake = _Upstreams()

    async def no_wait(self):
        return None

    monkeypatch.setattr("aiohttp.ClientSession", lambda *a, **k: fake)
    monkeypatch.setattr(RateLimiter, "acquire", no_wait)
    monkeypatch.setattr(RetryConfig, "calculate_delay", lambda self, attempt: 0)
    return fake


@pytest.fixture
def refreshes(monkeypatch):
    """Count the search index refreshes, and give tasks the test database."""
    calls = []
    # sync_service bound the pooled session maker before conftest replaced it.
    monkeypatch.setattr(
        sync_service, "async_session_maker", database.async_session_maker
    )

    async def fake_refresh(*args, **kwargs):
        calls.append(kwargs)
        return True

    monkeypatch.setattr(sync_service, "schedule_refresh_if_stale", fake_refresh)
    return calls


async def _cite(db, *pmids, record="REC-1", published_by=None):
    """Store one record that cites *pmids*, published when an actor is given."""
    content = {
        "id": record,
        "metaData": {"externalReferences": [{"id": f"PMID:{p}"} for p in pmids]},
    }
    row = Phenopacket(
        phenopacket_id=record,
        phenopacket=content,
        subject_id=record,
        subject_sex="UNKNOWN_SEX",
        state="published" if published_by else "draft",
        revision=1,
    )
    db.add(row)
    await db.flush()
    if published_by:
        revision = PhenopacketRevision(
            record_id=row.id,
            revision_number=1,
            state="published",
            content_jsonb=content,
            change_reason="init",
            actor_id=published_by.id,
            to_state="published",
            is_head_published=True,
        )
        db.add(revision)
        await db.flush()
        row.head_published_revision_id = revision.id
    await db.commit()


async def _sync(db, **plan_options):
    plan = await plan_publication_sync(db, **plan_options)
    return await run_publication_sync(db, plan, fetched_by="test")


async def _row(db, pmid):
    result = await db.execute(
        text(
            "SELECT title, abstract, coverage, license, pmcid, doi, "
            "medical_specialty, fulltext_fetched_at IS NOT NULL AS fetched, "
            "(SELECT COUNT(*) FROM publication_fulltext f WHERE f.pmid = m.pmid) "
            "AS passages FROM publication_metadata m WHERE pmid = :p"
        ),
        {"p": f"PMID:{pmid}"},
    )
    return result.first()


async def _placeholder(db, pmid, title="Title unavailable"):
    await db.execute(
        text(
            "INSERT INTO publication_metadata (pmid, title, authors) "
            "VALUES (:p, :t, '[]'::jsonb)"
        ),
        {"p": f"PMID:{pmid}", "t": title},
    )
    await db.commit()


@pytest.mark.asyncio
async def test_sync_stores_citation_abstract_and_full_text(db_session, upstreams):
    """The healthy path fills every column, and a second sync has nothing to do."""
    await _cite(db_session, 1, 2)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (2, 0)
    row = await _row(db_session, 1)
    assert row.title == "Title 1"
    assert row.abstract == "Abstract 1"
    assert (row.coverage, row.license, row.pmcid) == ("full_text", "CC-BY", "PMC1")
    assert row.passages == 2
    assert (await plan_publication_sync(db_session)).pmids == []


@pytest.mark.asyncio
@pytest.mark.parametrize("service", ["esummary", "efetch", "pubtator", "europepmc"])
async def test_forced_sync_with_one_upstream_down_loses_nothing(
    db_session, upstreams, service
):
    """Force used to delete all rows first, so any failure was permanent."""
    await _cite(db_session, 1, 2)
    await _sync(db_session)
    await db_session.execute(
        text(
            "UPDATE publication_metadata SET medical_specialty = '{nephrology}', "
            "fulltext_fetched_at = now() - interval '1 year'"
        )
    )
    await db_session.commit()
    before = [await _row(db_session, 1), await _row(db_session, 2)]

    upstreams.down = {service}
    counts = await _sync(db_session, force=True)

    assert counts.errors == 2
    assert [await _row(db_session, 1), await _row(db_session, 2)] == before


@pytest.mark.asyncio
async def test_outage_in_the_middle_of_a_batch_keeps_both_halves(
    db_session, upstreams, monkeypatch
):
    """What was fetched before the outage is stored, the rest stays pending."""
    await _cite(db_session, 1, 2, 3)
    real = upstreams._answer

    def fail_from_second(url, pmid):
        if pmid != "1":
            return _Response("", 502)
        return real(url, pmid)

    monkeypatch.setattr(upstreams, "_answer", fail_from_second)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (1, 2)
    assert (await _row(db_session, 1)).passages == 2
    assert await _row(db_session, 2) is None
    assert (await plan_publication_sync(db_session)).pmids == ["PMID:2", "PMID:3"]


def _bioc(*sections):
    passages = [
        {"infons": {"section_type": kind}, "text": content}
        for kind, content in sections
    ]
    document = {"pmid": 1, "pmcid": "PMC1", "passages": passages}
    return lambda pmid: _Response(json.dumps({"PubTator3": [document]}))


def _json(body):
    return lambda pmid: _Response(json.dumps(body))


INCOMPLETE = {
    "PubTator with title and abstract only": (
        "_pubtator",
        _bioc(("TITLE", "Title 1"), ("ABSTRACT", "Abstract 1")),
    ),
    "PubTator with an empty document list": ("_pubtator", _json({"PubTator3": []})),
    "PubTator with a truncated body": ("_pubtator", _bioc(("RESULTS", "R"))),
    "Europe PMC without a record": (
        "_europepmc",
        _json({"hitCount": 0, "resultList": {"result": []}}),
    ),
    "Europe PMC record without rights": (
        "_europepmc",
        _json({"resultList": {"result": [{"id": "1"}]}}),
    ),
    "efetch without the record": (
        "_efetch",
        lambda pmid: _Response("<PubmedArticleSet></PubmedArticleSet>"),
    ),
    "efetch without the abstract": (
        "_efetch",
        lambda pmid: _Response(
            "<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID>"
            "</MedlineCitation></PubmedArticle></PubmedArticleSet>"
        ),
    ),
    "esummary without the record": ("_esummary", _json({"result": {"uids": []}})),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", INCOMPLETE)
async def test_incomplete_answer_loses_nothing(db_session, upstreams, name):
    """HTTP 200 with a part missing is no statement about the publication."""
    await _cite(db_session, 1, 2)
    await _sync(db_session)
    await db_session.execute(
        text(
            "UPDATE publication_metadata SET "
            "fulltext_fetched_at = now() - interval '1 year'"
        )
    )
    await db_session.commit()
    before = await _row(db_session, 1)
    stale_time = "SELECT fulltext_fetched_at FROM publication_metadata WHERE pmid = :p"
    fetched_at = await db_session.scalar(text(stale_time), {"p": "PMID:1"})

    method, answer = INCOMPLETE[name]
    complete = getattr(upstreams, method)
    setattr(upstreams, method, lambda pmid: (answer if pmid == "1" else complete)(pmid))
    counts = await _sync(db_session, force=True)

    assert (counts.processed, counts.errors) == (1, 1)
    assert await _row(db_session, 1) == before
    if method != "_esummary":  # the full text itself was complete there
        after = await db_session.scalar(text(stale_time), {"p": "PMID:1"})
        assert after == fetched_at
        assert "PMID:1" in (await plan_publication_sync(db_session)).fulltexts


@pytest.mark.asyncio
async def test_title_and_abstract_are_no_full_text(db_session, upstreams):
    """PubTator has them for every paper, so the JATS fallback must still run."""
    await _cite(db_session, 1)
    upstreams._pubtator = _bioc(("TITLE", "Title 1"), ("ABSTRACT", "Abstract 1"))
    answer = upstreams._answer
    jats = (
        "<article><body><sec sec-type='results'><p>From JATS.</p></sec></body>"
        "</article>"
    )
    upstreams._answer = lambda url, pmid: (
        _Response(jats) if url.endswith("fullTextXML") else answer(url, pmid)
    )
    upstreams.get = lambda url, *, params=None, timeout=None: upstreams._answer(
        url, "1"
    )
    counts = await _sync(db_session)
    assert (counts.processed, counts.full_text_fetched) == (1, 1)
    texts = await db_session.scalars(
        text("SELECT text FROM publication_fulltext ORDER BY seq")
    )
    assert list(texts) == ["Abstract 1", "From JATS."]


@pytest.mark.asyncio
async def test_withdrawn_rights_apply_although_the_pmcid_lookup_fails(
    db_session, upstreams
):
    """The stored body has to go as soon as Europe PMC no longer permits it."""
    await _cite(db_session, 1)
    await _sync(db_session)
    assert (await _row(db_session, 1)).coverage == "full_text"
    await db_session.execute(
        text(
            "UPDATE publication_metadata SET "
            "fulltext_fetched_at = now() - interval '1 year'"
        )
    )
    await db_session.commit()

    upstreams._pubtator = _json(
        {
            "PubTator3": [
                {
                    "pmid": 1,
                    "passages": [
                        {"infons": {"section_type": "ABSTRACT"}, "text": "Abstract 1"}
                    ],
                }
            ]
        }
    )
    upstreams._europepmc = _json({"resultList": {"result": [{"isOpenAccess": "N"}]}})
    upstreams.down = {"idconv"}
    await _sync(db_session, force=True)

    assert (await _row(db_session, 1)).coverage == "abstract_only"
    texts = await db_session.scalars(text("SELECT text FROM publication_fulltext"))
    assert list(texts) == ["Abstract 1"]


@pytest.mark.asyncio
async def test_new_publication_without_body_is_abstract_only(db_session, upstreams):
    """The usual closed-access paper is complete and not fetched again."""
    await _cite(db_session, 1)
    upstreams._pubtator = _bioc(("TITLE", "Title 1"), ("ABSTRACT", "Abstract 1"))
    upstreams._europepmc = _json({"resultList": {"result": [{"isOpenAccess": "N"}]}})
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors, counts.license_skipped) == (1, 0, 0)
    assert (await _row(db_session, 1)).coverage == "abstract_only"
    assert (await plan_publication_sync(db_session)).pmids == []


@pytest.mark.asyncio
async def test_incomplete_answers_do_not_stop_the_sync(db_session, upstreams):
    """Only silence means an outage; gaps must not starve later publications."""
    gaps = sync._MAX_CONSECUTIVE_FAILURES + 1
    await _cite(db_session, *range(1, gaps + 2))
    complete = upstreams._efetch
    upstreams._efetch = lambda pmid: (
        complete(pmid)
        if int(pmid) > gaps
        else _Response("<PubmedArticleSet></PubmedArticleSet>")
    )
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (1, gaps)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "record",
    [
        ["not", "an", "object"],
        {"title": "T", "authors": ["A B"]},
        {"title": 5},
        {"title": "T", "pubdate": 2020},
        {"title": "NUL \x00 byte"},
    ],
)
async def test_malformed_record_fails_only_itself(db_session, upstreams, record):
    """The exception used to end the whole run, in the scripts too."""
    upstreams.records["1"] = record
    await _cite(db_session, 1, 2)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (1, 1)
    assert await _row(db_session, 1) is None
    assert (await _row(db_session, 2)).title == "Title 2"


@pytest.mark.asyncio
async def test_undecodable_answer_fails_only_itself(db_session, upstreams):
    """A body that is not UTF-8 raises UnicodeDecodeError, not a JSON error."""
    real = upstreams._esummary

    class Undecodable(_Response):
        async def json(self):
            return json.loads(b'"\xff"')

    upstreams._esummary = lambda pmid: Undecodable("") if pmid == "1" else real(pmid)
    await _cite(db_session, 1, 2)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (1, 1)


@pytest.mark.asyncio
async def test_sparse_citation_keeps_the_stored_fields(db_session, upstreams):
    """A record with only a title does not blank authors, year and DOI."""
    await _cite(db_session, 1)
    before = await get_publication_metadata("1", db_session)
    upstreams.records["1"] = {"title": "Corrected title", "articleids": None}
    after = await get_publication_metadata("1", db_session, force=True)
    assert after["title"] == "Corrected title"
    for field in ("authors", "journal", "year", "doi"):
        assert before[field] and after[field] == before[field]


@pytest.mark.asyncio
async def test_sync_stops_calling_an_upstream_that_is_down(db_session, upstreams):
    """A dead upstream is not asked for every single publication."""
    await _cite(db_session, *range(1, 31))
    upstreams.down = set(SERVICES)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (0, 30)
    assert upstreams.calls.count("esummary") == 3 * sync._MAX_CONSECUTIVE_FAILURES


@pytest.mark.asyncio
@pytest.mark.parametrize("title", ["Title unavailable", "Unknown"])
async def test_normal_sync_repairs_placeholder_rows(db_session, upstreams, title):
    """Rows from an earlier failed esummary call count as missing."""
    await _cite(db_session, 1)
    await _placeholder(db_session, 1, title)
    plan = await plan_publication_sync(db_session)
    assert (plan.cited, plan.cited_with_citation) == (1, 0)
    await _sync(db_session)
    assert (await _row(db_session, 1)).title == "Title 1"


@pytest.mark.asyncio
async def test_unknown_pmid_is_an_error_and_not_stored(db_session, upstreams):
    """The error record of esummary used to be stored as title "Unknown"."""
    upstreams.records["7"] = {"uid": "7", "error": "cannot get document summary"}
    await _cite(db_session, 7)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (0, 1)
    assert await _row(db_session, 7) is None


@pytest.mark.asyncio
async def test_unknown_pmids_do_not_look_like_an_outage(db_session, upstreams):
    """Many unknown PMIDs in a row must not stop the sync."""
    unknown = sync._MAX_CONSECUTIVE_FAILURES + 1
    for pmid in range(1, unknown + 1):
        upstreams.records[str(pmid)] = {"error": "cannot get document summary"}
    await _cite(db_session, *range(1, unknown + 2))
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (1, unknown)


@pytest.mark.asyncio
async def test_overlong_and_odd_citation_fields_are_stored(db_session, upstreams):
    """One odd record used to abort its insert and every later one."""
    upstreams.records["1"] = {
        "title": "",
        "booktitle": "A book",
        "pubdate": "Spring 2001",
        "fulljournalname": "J" * 300,
        "articleids": [{"idtype": "doi", "value": "10.1/" + "x" * 200}],
    }
    await _cite(db_session, 1, 2)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (2, 0)
    row = await _row(db_session, 1)
    assert (row.title, row.doi) == ("A book", None)


@pytest.mark.asyncio
async def test_failed_insert_does_not_break_later_publications(
    db_session, upstreams, monkeypatch
):
    """The session is rolled back after a database error."""
    from app.publications import service

    monkeypatch.setattr(service, "_MAX_DOI_LENGTH", 10_000)
    upstreams.records["1"] = {
        "title": "T",
        "articleids": [{"idtype": "doi", "value": "x" * 200}],
    }
    await _cite(db_session, 1, 2)
    counts = await _sync(db_session)
    assert (counts.processed, counts.errors) == (1, 1)
    assert (await _row(db_session, 2)).title == "Title 2"


@pytest.mark.asyncio
async def test_metadata_fetch_does_not_hold_a_transaction(db_session, upstreams):
    """Twenty slow PubMed calls used to occupy the whole connection pool."""
    seen = []
    real = upstreams._esummary

    def spy(pmid):
        seen.append(db_session.in_transaction())
        return real(pmid)

    upstreams._esummary = spy
    await get_publication_metadata("1", db_session)
    assert seen == [False]


@pytest.mark.asyncio
async def test_error_envelope_is_not_a_missing_publication(db_session, upstreams):
    """NCBI reports overload with HTTP 200 and no result block."""
    upstreams._esummary = lambda pmid: _Response('{"error": "API rate limit"}')
    with pytest.raises(PubMedAPIError):
        await get_publication_metadata("1", db_session)


@pytest.mark.asyncio
async def test_metadata_refresh_keeps_columns_of_other_writers(db_session, upstreams):
    """A forced citation refresh returns and keeps abstract and specialty."""
    await _cite(db_session, 1)
    await _sync(db_session)
    await db_session.execute(
        text("UPDATE publication_metadata SET medical_specialty = '{nephrology}'")
    )
    await db_session.commit()
    metadata = await get_publication_metadata("1", db_session, force=True)
    assert metadata["abstract"] == "Abstract 1"
    assert metadata["medical_specialty"] == ["nephrology"]
    assert (await _row(db_session, 1)).coverage == "full_text"


# --- Public metadata route ------------------------------------------------------


@pytest.mark.asyncio
async def test_anonymous_miss_for_uncited_pmid_is_404_without_a_call(
    async_client, db_session, upstreams
):
    """Anonymous callers cannot make the server fetch and store any PMID."""
    await _cite(db_session, 5)  # a draft does not count
    for pmid in (5, 6):
        response = await async_client.get(f"/api/v2/publications/{pmid}/metadata")
        assert response.status_code == 404
    assert upstreams.calls == []


@pytest.mark.asyncio
async def test_anonymous_miss_for_published_pmid_is_fetched_once(
    async_client, db_session, admin_user, upstreams
):
    """A publication of a published record is loaded on first use."""
    await _cite(db_session, 5, published_by=admin_user)
    for _ in range(2):
        response = await async_client.get("/api/v2/publications/5/metadata")
        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Title 5"
    assert upstreams.calls == ["esummary"]


@pytest.mark.asyncio
async def test_curator_may_look_up_an_uncited_pmid(
    async_client, curator_headers, upstreams
):
    """Curators check a publication before they cite it."""
    response = await async_client.get(
        "/api/v2/publications/9/metadata", headers=curator_headers
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_metadata_misses_are_rate_limited(async_client, upstreams):
    """Misses count against the client's budget, hits do not."""
    codes = [
        (await async_client.get(f"/api/v2/publications/{n}/metadata")).status_code
        for n in range(1, 8)
    ]
    assert codes[:5] == [404] * 5
    assert 429 in codes[5:]


@pytest.mark.asyncio
async def test_stored_citation_of_a_draft_is_not_public(
    async_client, curator_headers, db_session, upstreams
):
    """The stored row used to be served before the check, revealing the draft."""
    await _cite(db_session, 5)
    await _sync(db_session)
    url = "/api/v2/publications/{}/metadata"
    stored = await async_client.get(url.format(5))
    unknown = await async_client.get(url.format(6))
    assert (stored.status_code, unknown.status_code) == (404, 404)
    assert stored.text.replace("PMID:5", "PMID:6") == unknown.text or (
        stored.json()["detail"].replace("5", "6") == unknown.json()["detail"]
    )
    response = await async_client.get(url.format(5), headers=curator_headers)
    assert response.json()["title"] == "Title 5"


@pytest.mark.asyncio
async def test_metadata_route_when_pubmed_is_down(
    async_client, db_session, admin_user, upstreams
):
    """No row: 503. Placeholder row: serve it, since the page needs the rest."""
    await _cite(db_session, 5, published_by=admin_user)
    upstreams.down = {"esummary"}
    response = await async_client.get("/api/v2/publications/5/metadata")
    assert response.status_code == 503
    await _placeholder(db_session, 5)
    response = await async_client.get("/api/v2/publications/5/metadata")
    assert response.status_code == 200
    assert response.json()["title"] == "Title unavailable"


@pytest.mark.asyncio
async def test_unknown_pmid_is_404_on_the_route(
    async_client, curator_headers, db_session, upstreams
):
    """The unknown record is neither served nor stored."""
    upstreams.records["9"] = {"error": "cannot get document summary"}
    response = await async_client.get(
        "/api/v2/publications/9/metadata", headers=curator_headers
    )
    assert response.status_code == 404
    assert await _row(db_session, 9) is None
    with pytest.raises(PubMedNotFoundError):
        await get_publication_metadata("9", db_session)


# --- Admin routes and task state ------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expected"),
    [("/api/v2/admin/sync/publications", 2), ("/api/v2/publications/sync", 2)],
)
async def test_both_sync_routes_run_the_same_task(
    async_client, admin_headers, db_session, upstreams, refreshes, path, expected
):
    """Both routes sync everything that is due and refresh the search index."""
    await _cite(db_session, 1, 2)
    response = await async_client.post(path, headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("items_to_process", body.get("to_fetch")) == expected
    task = await get_sync_task_store().get_latest(TaskKind.PUBLICATION)
    assert (task.status, task.processed) == (TaskStatus.COMPLETED, 2)
    assert (await _row(db_session, 1)).passages == 2
    assert len(refreshes) == 1


@pytest.mark.asyncio
async def test_publications_sync_counts_only_cited_rows(
    async_client, admin_headers, db_session, upstreams, refreshes
):
    """Rows of uncited publications used to hide missing ones."""
    await _placeholder(db_session, 100, "Stored but not cited")
    await _cite(db_session, 1)
    body = (
        await async_client.post("/api/v2/publications/sync", headers=admin_headers)
    ).json()
    assert (body["total_pmids"], body["already_stored"], body["to_fetch"]) == (1, 0, 1)


@pytest.mark.asyncio
async def test_forced_admin_sync_reports_errors_and_deletes_nothing(
    async_client, admin_headers, db_session, upstreams, refreshes
):
    """Force with PubMed down: old citation stays, the task says so."""
    await _cite(db_session, 1)
    await _sync(db_session)
    before = await _row(db_session, 1)
    upstreams.down = {"esummary"}
    response = await async_client.post(
        "/api/v2/admin/sync/publications?force=true", headers=admin_headers
    )
    assert response.json()["items_to_process"] == 1
    status = (
        await async_client.get(
            "/api/v2/admin/sync/publications/status", headers=admin_headers
        )
    ).json()
    assert status["status"] == "completed_with_errors"
    assert (status["processed"], status["errors"], status["total"]) == (0, 1, 1)
    assert await _row(db_session, 1) == before


@pytest.mark.asyncio
async def test_second_start_returns_the_running_task(
    async_client, admin_headers, db_session, upstreams
):
    """Two parallel syncs would fetch everything twice."""
    await _cite(db_session, 1)
    running = await get_sync_task_store().create(TaskKind.PUBLICATION, total=1)
    response = await async_client.post(
        "/api/v2/admin/sync/publications", headers=admin_headers
    )
    assert response.json()["task_id"] == running.task_id
    assert upstreams.calls == []


@pytest.mark.asyncio
async def test_admin_statistics_pending_matches_the_plan(
    async_client, admin_headers, db_session
):
    """Uncited rows used to make the pending number wrong or negative."""
    for pmid in (100, 101, 102):
        await _placeholder(db_session, pmid, "Stored but not cited")
    await _cite(db_session, 1)
    body = (
        await async_client.get("/api/v2/admin/statistics", headers=admin_headers)
    ).json()
    assert body["publications"]["pending_sync"] == 1
    assert body["publications"]["referenced"] == 1


@pytest.mark.asyncio
async def test_restart_fails_a_task_and_frees_its_kind():
    """A dead task must neither look alive nor block the next sync for a day."""
    store = SyncTaskStore()
    task = await store.create(TaskKind.VARIANT, total=3)
    await store.mark_running(task.task_id)
    assert (await store.get_active(TaskKind.VARIANT)).task_id == task.task_id
    # What the expiry does once the worker is gone.
    await store._cache.delete(f"{task_state.HEARTBEAT_PREFIX}{task.task_id}")
    assert (await store.get(task.task_id)).status == TaskStatus.FAILED
    assert await store.get_active(TaskKind.VARIANT) is None


@pytest.mark.asyncio
async def test_slow_item_does_not_look_like_a_restart(monkeypatch):
    """The heartbeat is independent of progress, for example in an outage."""
    monkeypatch.setattr(task_state, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
    store = SyncTaskStore()
    task = await store.create(TaskKind.VARIANT, total=1)
    key = f"{task_state.HEARTBEAT_PREFIX}{task.task_id}"

    @sync_service._kept_alive
    async def slow_item(task_id, store):
        await store.mark_running(task_id)
        await store._cache.delete(key)
        await asyncio.sleep(0.2)
        assert await store.get_active(TaskKind.VARIANT) is not None

    await slow_item(task.task_id, store)
    await store._cache.delete(key)
    await asyncio.sleep(0.05)
    assert await store._cache.get(key) is None, "the heartbeat ends with the task"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind, path",
    [
        (TaskKind.PUBLICATION, "publications"),
        (TaskKind.VARIANT, "variants"),
        (TaskKind.GENES, "genes"),
    ],
)
async def test_running_task_is_returned_for_every_kind(
    async_client, admin_headers, kind, path
):
    """A second start of the same kind answers with the task that runs."""
    task = await get_sync_task_store().create(kind, total=1)
    response = await async_client.post(
        f"/api/v2/admin/sync/{path}", headers=admin_headers
    )
    assert response.json()["task_id"] == task.task_id


@pytest.mark.asyncio
async def test_progress_counts_failed_items_too():
    """A sync in which half the items fail still reaches 100 percent."""
    store = SyncTaskStore()
    task = await store.create(TaskKind.VARIANT, total=4)
    state = await store.update_counts(task.task_id, processed=1, errors=2)
    assert state.progress == pytest.approx(75.0)
