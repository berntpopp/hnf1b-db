"""Integration tests for per-publication orchestration (real Postgres).

Exercise the fetch -> license-gate -> chunk -> persist flow via injected fake
fetchers (no network), the batch sync aggregation/error-isolation, and the
embedding backfill driver with the deterministic FakeEmbeddingProvider.
"""

import pytest
from sqlalchemy import text

from app.publications.fulltext import persistence
from app.publications.fulltext.embeddings import FakeEmbeddingProvider
from app.publications.fulltext.orchestrator import (
    PublicationFetchers,
    backfill_embeddings,
    process_publication,
)
from app.publications.fulltext.types import (
    AbstractResult,
    FullTextResult,
    RawSection,
    UpstreamFetchError,
)

ALLOWED = ["CC0", "CC-BY", "CC-BY-NC", "PMC-OA"]


@pytest.fixture(autouse=True)
async def _citations(db_session):
    """Store a citation for every PMID below: full text is only added to those."""
    await db_session.execute(
        text(
            "INSERT INTO publication_metadata (pmid, title, authors) "
            "SELECT 'PMID:' || n, 'A title', '[]'::jsonb "
            "FROM unnest(ARRAY[10, 11, 12, 13, 14, 15, 30]) AS n"
        )
    )
    await db_session.commit()


_BODY = (
    RawSection(
        "methods",
        "We performed HNF1B targeted next generation sequencing "
        "in a cohort of children with cystic kidney disease.",
        0,
    ),
    RawSection(
        "results",
        "Renal cysts and maturity onset diabetes of the young "
        "were the most frequent findings in carriers.",
        1,
    ),
)


def _fetchers(abstract_text, fulltext):
    async def fa(pmid):
        return (
            AbstractResult(f"PMID:{pmid.replace('PMID:', '')}", abstract_text)
            if abstract_text is not None
            else None
        )

    async def ff(pmid):
        return fulltext

    return PublicationFetchers(fetch_abstract=fa, fetch_fulltext=ff)


async def _coverage(db, pmid):
    row = (
        await db.execute(
            text(
                "SELECT coverage, abstract, license, pmcid FROM publication_metadata "
                "WHERE pmid=:p"
            ),
            {"p": pmid},
        )
    ).first()
    return row


@pytest.mark.asyncio
async def test_full_text_path_persists_passages(db_session):
    ft = FullTextResult("PMID:10", "PMC10", "cc by", True, _BODY, "pubtator_full_bioc")
    fetchers = _fetchers("An abstract.", ft)
    outcome = await process_publication(
        db_session, "10", fetchers=fetchers, allowed_licenses=ALLOWED
    )
    assert outcome.coverage == "full_text"
    assert outcome.full_text_fetched is True
    assert outcome.abstract_fetched is True
    assert outcome.license_skipped is False
    assert outcome.passages_written >= 2
    row = await _coverage(db_session, "PMID:10")
    assert row.coverage == "full_text"
    assert row.license == "CC-BY"
    assert row.pmcid == "PMC10"
    assert row.abstract == "An abstract."
    n = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM publication_fulltext WHERE pmid='PMID:10'")
        )
    ).scalar()
    assert n == outcome.passages_written


@pytest.mark.asyncio
async def test_license_gate_drops_body(db_session):
    # Non-OA + a license outside the allow-set -> licensed body dropped, but the
    # abstract is kept AND stored as a retrievable passage so the publication is
    # still searchable via the passages / RAG endpoint.
    ft = FullTextResult(
        "PMID:11", "PMC11", "cc by-nc-nd", False, _BODY, "pubtator_full_bioc"
    )
    fetchers = _fetchers("Has an abstract.", ft)
    outcome = await process_publication(
        db_session, "11", fetchers=fetchers, allowed_licenses=ALLOWED
    )
    assert outcome.coverage == "abstract_only"
    assert outcome.license_skipped is True
    rows = (
        await db_session.execute(
            text(
                "SELECT section, source FROM publication_fulltext WHERE pmid='PMID:11'"
            )
        )
    ).fetchall()
    # The licensed body was dropped; only the abstract survives, as an
    # efetch-sourced abstract passage.
    assert rows, "abstract must remain retrievable even when the body is gated"
    assert {r.section for r in rows} == {"abstract"}
    assert {r.source for r in rows} == {"pubmed_efetch_abstract"}
    assert outcome.passages_written == len(rows)


@pytest.mark.asyncio
async def test_abstract_only_stored_as_passage_when_no_full_text(db_session):
    # No open-access full text at all, but an abstract exists -> the abstract is
    # chunked into publication_fulltext so abstract-only pubs (~half the corpus)
    # are not invisible to hybrid retrieval.
    outcome = await process_publication(
        db_session,
        "15",
        fetchers=_fetchers("Cystic kidney disease in HNF1B carriers.", None),
        allowed_licenses=ALLOWED,
    )
    assert outcome.coverage == "abstract_only"
    assert outcome.passages_written >= 1
    rows = (
        await db_session.execute(
            text(
                "SELECT section, source, text FROM publication_fulltext "
                "WHERE pmid='PMID:15' ORDER BY seq"
            )
        )
    ).fetchall()
    assert rows[0].section == "abstract"
    assert rows[0].source == "pubmed_efetch_abstract"
    assert "Cystic kidney disease" in rows[0].text


@pytest.mark.asyncio
async def test_open_access_without_license_kept_via_pmc_oa(db_session):
    # No explicit license but open access -> PMC-OA escape hatch permits body.
    ft = FullTextResult("PMID:12", "PMC12", None, True, _BODY, "pubtator_full_bioc")
    outcome = await process_publication(
        db_session, "12", fetchers=_fetchers(None, ft), allowed_licenses=ALLOWED
    )
    assert outcome.coverage == "full_text"
    assert outcome.passages_written >= 2


@pytest.mark.asyncio
async def test_title_only_when_nothing_available(db_session):
    outcome = await process_publication(
        db_session, "13", fetchers=_fetchers(None, None), allowed_licenses=ALLOWED
    )
    assert outcome.coverage == "title_only"
    assert outcome.passages_written == 0


@pytest.mark.asyncio
async def test_passage_ids_unique_across_repeated_sections(db_session):
    body = (
        RawSection("methods", "First methods block about sequencing.", 0),
        RawSection("methods", "Second methods block about validation.", 1),
    )
    ft = FullTextResult("PMID:14", "PMC14", "cc by", True, body, "pubtator_full_bioc")
    await process_publication(
        db_session, "14", fetchers=_fetchers(None, ft), allowed_licenses=ALLOWED
    )
    ids = [
        r.passage_id
        for r in (
            await db_session.execute(
                text(
                    "SELECT passage_id FROM publication_fulltext WHERE pmid='PMID:14' "
                    "ORDER BY seq"
                )
            )
        ).fetchall()
    ]
    assert len(ids) == len(set(ids))  # unique
    assert ids == ["PMID:14:methods:0", "PMID:14:methods:1"]


@pytest.mark.asyncio
async def test_backfill_embeddings_idempotent(db_session):
    ft = FullTextResult("PMID:30", "PMC30", "cc by", True, _BODY, "pubtator_full_bioc")
    await process_publication(
        db_session, "30", fetchers=_fetchers(None, ft), allowed_licenses=ALLOWED
    )
    provider = FakeEmbeddingProvider(dim=384)
    embedded = await backfill_embeddings(db_session, provider, batch_size=8)
    assert embedded >= 2
    stored = await persistence.count_embeddings(
        db_session, model_name=provider.model_name
    )
    assert stored == embedded
    # Re-run: nothing stale -> zero new embeddings.
    again = await backfill_embeddings(db_session, provider, batch_size=8)
    assert again == 0


async def _store_full_text(db, pmid="30"):
    """Store an abstract and two license-permitted body passages for *pmid*."""
    ft = FullTextResult(
        f"PMID:{pmid}", "PMC30", "cc by", True, _BODY, "pubtator_full_bioc"
    )
    await process_publication(
        db, pmid, fetchers=_fetchers("Stored.", ft), allowed_licenses=ALLOWED
    )
    return await _snapshot(db, pmid)


async def _snapshot(db, pmid="30"):
    """Return everything the full-text sync owns for *pmid*."""
    metadata = (
        await db.execute(
            text(
                "SELECT abstract, coverage, license, pmcid, fulltext_fetched_at "
                "FROM publication_metadata WHERE pmid = :p"
            ),
            {"p": f"PMID:{pmid}"},
        )
    ).one()
    passages = (
        await db.execute(
            text(
                "SELECT fetched_at, text FROM publication_fulltext WHERE pmid = :p ORDER BY seq"
            ),
            {"p": f"PMID:{pmid}"},
        )
    ).fetchall()
    return tuple(metadata), [tuple(p) for p in passages]


async def _down(pmid):
    raise UpstreamFetchError("HTTP 503")


@pytest.mark.asyncio
async def test_total_outage_changes_nothing(db_session):
    """An outage once emptied the abstract, the coverage and all passages."""
    before = await _store_full_text(db_session)
    outcome = await process_publication(
        db_session,
        "30",
        fetchers=PublicationFetchers(fetch_abstract=_down, fetch_fulltext=_down),
        allowed_licenses=ALLOWED,
    )
    assert "abstract" in outcome.error and "full text" in outcome.error
    assert await _snapshot(db_session) == before


@pytest.mark.asyncio
async def test_failed_abstract_keeps_the_stored_one(db_session):
    """Only the full-text leg works: the abstract stays, the body is refreshed."""
    before, _ = await _store_full_text(db_session)
    body = (RawSection("results", "A corrected results section. " * 5, 0),)
    ft = FullTextResult("PMID:30", "PMC30", "cc by", True, body)
    outcome = await process_publication(
        db_session,
        "30",
        fetchers=PublicationFetchers(
            fetch_abstract=_down, fetch_fulltext=_fetchers(None, ft).fetch_fulltext
        ),
        allowed_licenses=ALLOWED,
    )
    assert outcome.error == "abstract: HTTP 503"
    after, passages = await _snapshot(db_session)
    assert after == before  # includes fulltext_fetched_at, so a retry follows
    assert [p[1] for p in passages] == [
        "Stored.",
        ("A corrected results section. " * 5).strip(),
    ]


@pytest.mark.asyncio
async def test_failed_full_text_keeps_the_stored_body(db_session):
    """Only the abstract leg works: coverage, license and passages stay."""
    before, passages = await _store_full_text(db_session)
    outcome = await process_publication(
        db_session,
        "30",
        fetchers=PublicationFetchers(
            fetch_abstract=_fetchers("New.", None).fetch_abstract, fetch_fulltext=_down
        ),
        allowed_licenses=ALLOWED,
    )
    assert outcome.error == "full text: HTTP 503"
    after, passages_after = await _snapshot(db_session)
    assert after == ("New.", *before[1:])
    assert passages_after == passages


@pytest.mark.asyncio
async def test_failed_full_text_still_stores_a_first_abstract(db_session):
    """A new publication gets its abstract, and stays due for the full text."""
    await process_publication(
        db_session,
        "13",
        fetchers=PublicationFetchers(
            fetch_abstract=_fetchers("First.", None).fetch_abstract,
            fetch_fulltext=_down,
        ),
        allowed_licenses=ALLOWED,
    )
    metadata, passages = await _snapshot(db_session, "13")
    assert metadata == ("First.", "abstract_only", None, None, None)
    assert [p[1] for p in passages] == ["First."]


@pytest.mark.asyncio
async def test_body_missing_upstream_is_kept_while_the_license_permits_it(db_session):
    """PubTator can drop a document again; the stored copy is still licensed."""
    before, passages = await _store_full_text(db_session)
    ft = FullTextResult("PMID:30", None, "cc by", True, ())
    outcome = await process_publication(
        db_session, "30", fetchers=_fetchers("Stored.", ft), allowed_licenses=ALLOWED
    )
    assert "no body" in outcome.error
    after, passages_after = await _snapshot(db_session)
    assert after == before  # includes fulltext_fetched_at, so a retry follows
    assert passages_after == passages


@pytest.mark.asyncio
async def test_body_is_dropped_when_the_license_is_withdrawn(db_session):
    """The license gate still wins over keeping stored text."""
    await _store_full_text(db_session)
    ft = FullTextResult("PMID:30", "PMC30", None, False, ())
    await process_publication(
        db_session, "30", fetchers=_fetchers("Stored.", ft), allowed_licenses=ALLOWED
    )
    metadata, passages = await _snapshot(db_session)
    assert metadata[1] == "abstract_only"
    assert [p[1] for p in passages] == ["Stored."]


@pytest.mark.asyncio
async def test_unchanged_passages_keep_their_embeddings(db_session):
    """A refresh without new text must not cascade to the embeddings."""
    _, passages = await _store_full_text(db_session)
    provider = FakeEmbeddingProvider(dim=384)
    embedded = await backfill_embeddings(db_session, provider)
    _, passages_after = await _store_full_text(db_session)
    assert passages_after == passages
    assert (
        await persistence.count_embeddings(db_session, model_name=provider.model_name)
        == embedded
        == 3
    )


@pytest.mark.asyncio
async def test_publication_without_citation_is_not_stored(db_session):
    """No placeholder row: it would look like a stored citation forever."""
    outcome = await process_publication(
        db_session, "99", fetchers=_fetchers("abs", None), allowed_licenses=ALLOWED
    )
    assert outcome.error == "no citation stored"
    count = await db_session.scalar(
        text("SELECT COUNT(*) FROM publication_metadata WHERE pmid = 'PMID:99'")
    )
    assert count == 0


@pytest.mark.asyncio
async def test_backfill_embeddings_reads_the_corpus_once(db_session, monkeypatch):
    """Every batch used to reload and hash all passages again."""
    await _store_full_text(db_session)
    calls = []
    real = persistence.fetch_passages_needing_embedding

    async def counting(*args, **kwargs):
        calls.append(kwargs)
        return await real(*args, **kwargs)

    monkeypatch.setattr(persistence, "fetch_passages_needing_embedding", counting)
    provider = FakeEmbeddingProvider(dim=384)
    assert await backfill_embeddings(db_session, provider, batch_size=1) == 3
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_backfill_embeddings_honours_max_passages(db_session):
    """The cap counts passages, not batches."""
    await _store_full_text(db_session)
    provider = FakeEmbeddingProvider(dim=384)
    assert await backfill_embeddings(db_session, provider, max_passages=2) == 2
