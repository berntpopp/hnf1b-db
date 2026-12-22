"""API tests for ``GET /api/v2/publications/passages`` (real Postgres).

The dense leg requires sentence-transformers (absent in CI), so the public
endpoint exercises the lexical path; ``rerank=rrf`` gracefully degrades to
lexical and the response reports it.
"""

import inspect

import pytest
from sqlalchemy import text

from app.models.user import User
from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.publications.fulltext import persistence
from app.publications.fulltext.types import PassageRow

PMID = "PMID:5"
_PASSAGES = [
    PassageRow(
        PMID,
        "PMID:5:methods:0",
        "methods",
        0,
        "HNF1B sequencing in a cystic kidney disease cohort",
        50,
        8,
        "pubtator_full_bioc",
    ),
    PassageRow(
        PMID,
        "PMID:5:results:0",
        "results",
        1,
        "renal cysts and diabetes mellitus were frequent",
        47,
        7,
        "pubtator_full_bioc",
    ),
]


async def _store_citation(db, pmid, *, title):
    """Insert the citation row that passages refer to."""
    await db.execute(
        text(
            "INSERT INTO publication_metadata (pmid, title, authors) "
            "VALUES (:pmid, :title, '[]'::jsonb)"
        ),
        {"pmid": pmid, "title": title},
    )


async def _publish_citation(db, pmid):
    """Store a published record that cites *pmid*; only such papers are public."""
    actor = User(username="actor", email="actor@example.test", hashed_password="x")
    db.add(actor)
    await db.flush()
    content = {"id": "citing", "metaData": {"externalReferences": [{"id": pmid}]}}
    record = Phenopacket(phenopacket_id="citing", phenopacket=content, state="draft")
    db.add(record)
    await db.flush()
    revision = PhenopacketRevision(
        record_id=record.id,
        revision_number=1,
        state="published",
        content_jsonb=content,
        change_reason="init",
        actor_id=actor.id,
        to_state="published",
    )
    db.add(revision)
    await db.flush()
    record.state = "published"
    record.head_published_revision_id = revision.id
    await db.commit()
    return record


async def _seed(db, *, cited=True):
    await _store_citation(db, PMID, title="Seed")
    await db.execute(
        text("UPDATE publication_metadata SET coverage='full_text' WHERE pmid=:p"),
        {"p": PMID},
    )
    await persistence.replace_passages(db, PMID, _PASSAGES)
    await db.commit()
    if cited:
        await _publish_citation(db, PMID)


@pytest.mark.asyncio
async def test_passages_endpoint_returns_ranked_hits(async_client, db_session):
    await _seed(db_session)
    resp = await async_client.get(
        "/api/v2/publications/passages",
        params={"q": "cystic kidney", "rerank": "lexical"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["passages"]
    top = body["passages"][0]
    assert top["passage_id"].startswith("PMID:5:")
    assert top["text"]  # full mode
    assert top["score"] > 0
    meta = body["meta"]
    assert meta["rerank_used"] == "lexical"
    assert meta["total"] == len(body["passages"])
    assert meta["lexical_candidate_count"] >= 1


@pytest.mark.asyncio
async def test_passages_ids_only_mode(async_client, db_session):
    await _seed(db_session)
    resp = await async_client.get(
        "/api/v2/publications/passages",
        params={"q": "kidney", "mode": "ids_only", "rerank": "lexical"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["passages"]
    assert all(p["text"] is None for p in body["passages"])


@pytest.mark.asyncio
async def test_passages_brief_mode_has_snippet(async_client, db_session):
    await _seed(db_session)
    resp = await async_client.get(
        "/api/v2/publications/passages",
        params={"q": "cystic kidney", "mode": "brief", "rerank": "lexical"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["passages"]
    assert any(p["snippet"] for p in body["passages"])


@pytest.mark.asyncio
async def test_passages_rrf_degrades_to_lexical_without_embeddings(
    async_client, db_session
):
    await _seed(db_session)
    resp = await async_client.get(
        "/api/v2/publications/passages", params={"q": "kidney", "rerank": "rrf"}
    )
    assert resp.status_code == 200
    # No embedding provider in CI -> dense disabled, reported as lexical.
    meta = resp.json()["meta"]
    assert meta["rerank_used"] == "lexical"
    # The silent hybrid->lexical degradation must be explicit in meta.
    assert meta["embeddings_available"] is False


@pytest.mark.asyncio
async def test_passages_section_filter(async_client, db_session):
    await _seed(db_session)
    resp = await async_client.get(
        "/api/v2/publications/passages",
        params={"q": "diabetes", "sections": "results", "rerank": "lexical"},
    )
    assert resp.status_code == 200
    assert {p["section"] for p in resp.json()["passages"]} == {"results"}


@pytest.mark.asyncio
async def test_passages_invalid_rerank_400(async_client, db_session):
    await _seed(db_session)
    resp = await async_client.get(
        "/api/v2/publications/passages", params={"q": "kidney", "rerank": "nope"}
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_passages_requires_query(async_client, db_session):
    resp = await async_client.get("/api/v2/publications/passages")
    assert resp.status_code == 422  # missing required q


@pytest.mark.asyncio
async def test_shared_provider_async_offloaded():
    """Verify _shared_provider is an async function that uses thread offloading and caching."""
    from app.publications.endpoints.passages_route import (
        _PROVIDER_CACHE,
        _shared_provider,
    )

    assert inspect.iscoroutinefunction(_shared_provider)
    p1 = await _shared_provider()
    p2 = await _shared_provider()
    assert p1 is p2
    assert "provider" in _PROVIDER_CACHE


@pytest.mark.asyncio
async def test_suggest_phenotypes_from_passages(async_client, db_session):
    """Verify suggest-phenotypes extracts terms from stored passages with bare or prefixed PMID."""
    await _seed(db_session)

    # Bare PMID
    resp = await async_client.get(
        "/api/v2/publications/passages/suggest-phenotypes",
        params={"pmid": "5"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pmid"] == "5"
    hpo_ids = {s["hpo_id"]: s for s in body["suggestions"]}
    assert (
        "HP:0000107" in hpo_ids
    )  # Renal cyst (from "cystic kidney disease" / "renal cysts")
    assert hpo_ids["HP:0000107"]["excluded"] is False
    assert "HP:0000819" in hpo_ids  # Diabetes mellitus
    assert hpo_ids["HP:0000819"]["excluded"] is False

    # Prefixed PMID
    resp2 = await async_client.get(
        "/api/v2/publications/passages/suggest-phenotypes",
        params={"pmid": "PMID:5"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["pmid"] == "5"


@pytest.mark.asyncio
async def test_suggest_phenotypes_with_negation(async_client, db_session):
    """Verify negation cues are scoped to the local clause around each phenotype."""
    negated_pmid = "PMID:99"
    await _store_citation(db_session, negated_pmid, title="Negation test")
    passages = [
        PassageRow(
            negated_pmid,
            "PMID:99:results:0",
            "results",
            0,
            "The patient had no hypomagnesemia and renal insufficiency was absent. "
            "The patient had renal cysts but no diabetes mellitus.",
            125,
            20,
            "pubtator_full_bioc",
        )
    ]
    await persistence.replace_passages(db_session, negated_pmid, passages)
    await _publish_citation(db_session, negated_pmid)

    resp = await async_client.get(
        "/api/v2/publications/passages/suggest-phenotypes",
        params={"pmid": "99"},
    )
    assert resp.status_code == 200
    body = resp.json()
    hpo_map = {s["hpo_id"]: s for s in body["suggestions"]}
    assert "HP:0002917" in hpo_map  # Hypomagnesemia
    assert hpo_map["HP:0002917"]["excluded"] is True
    assert "HP:0000083" in hpo_map  # Renal insufficiency
    assert hpo_map["HP:0000083"]["excluded"] is True
    assert "HP:0000107" in hpo_map  # Renal cyst (positive in first clause)
    assert hpo_map["HP:0000107"]["excluded"] is False
    assert "HP:0000819" in hpo_map  # Diabetes mellitus (negated in second clause)
    assert hpo_map["HP:0000819"]["excluded"] is True


@pytest.mark.asyncio
async def test_suggest_phenotypes_fallback_to_metadata(async_client, db_session):
    """Verify fallback to publication_metadata when no fulltext passages exist."""
    meta_pmid = "PMID:88"
    await _store_citation(
        db_session, meta_pmid, title="Renal study without hypokalemia"
    )
    await db_session.execute(
        text(
            "UPDATE publication_metadata "
            "SET abstract='Patient presenting with multicystic kidney dysplasia.' "
            "WHERE pmid=:p"
        ),
        {"p": meta_pmid},
    )
    await _publish_citation(db_session, meta_pmid)

    resp = await async_client.get(
        "/api/v2/publications/passages/suggest-phenotypes",
        params={"pmid": "88"},
    )
    assert resp.status_code == 200
    body = resp.json()
    hpo_map = {s["hpo_id"]: s for s in body["suggestions"]}
    assert "HP:0000003" in hpo_map  # Multicystic kidney dysplasia
    assert hpo_map["HP:0000003"]["excluded"] is False
    assert hpo_map["HP:0000003"]["section"] == "abstract"
    assert "HP:0002900" in hpo_map  # Hypokalemia
    assert hpo_map["HP:0002900"]["excluded"] is True
    assert hpo_map["HP:0002900"]["section"] == "title"


PASSAGES_URL = "/api/v2/publications/passages"
SUGGEST_URL = f"{PASSAGES_URL}/suggest-phenotypes"


@pytest.mark.asyncio
@pytest.mark.parametrize("cited_by", ["nothing", "deleted", "archived"])
async def test_papers_without_a_published_citation_are_for_curators_only(
    async_client, db_session, curator_headers, auth_headers, cited_by
):
    """Their passages would reveal which paper an unpublished record is about."""
    await _seed(db_session, cited=False)
    if cited_by != "nothing":
        record = await _publish_citation(db_session, PMID)
        change = "deleted_at = now()" if cited_by == "deleted" else "state = 'archived'"
        await db_session.execute(
            text(f"UPDATE phenopackets SET {change} WHERE id = :id"),
            {"id": record.id},
        )
        await db_session.commit()

    for headers in (None, auth_headers):
        for params in ({"q": "kidney"}, {"q": "kidney", "pmids": "5"}):
            body = (
                await async_client.get(PASSAGES_URL, params=params, headers=headers)
            ).json()
            assert body["passages"] == []
            assert body["meta"]["lexical_candidate_count"] == 0
        response = await async_client.get(
            SUGGEST_URL, params={"pmid": "5"}, headers=headers
        )
        assert response.status_code == 200
        assert response.json()["suggestions"] == []

    body = await async_client.get(
        PASSAGES_URL, params={"q": "kidney"}, headers=curator_headers
    )
    assert body.json()["passages"]
    body = await async_client.get(
        SUGGEST_URL, params={"pmid": "5"}, headers=curator_headers
    )
    assert body.json()["suggestions"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "params"),
    [
        (PASSAGES_URL, {"q": "\x00"}),
        (PASSAGES_URL, {"q": "kidney", "pmids": "\x00"}),
        (PASSAGES_URL, {"q": "kidney", "sections": "\x00"}),
        (SUGGEST_URL, {"pmid": "\x00"}),
        ("/api/v2/publications/", {"q": "\x00"}),
        ("/api/v2/publications/", {"filter[year]": 10**12}),
        ("/api/v2/publications/", {"filter[year_gte]": 10**12}),
        ("/api/v2/publications/", {"filter[year_lte]": -(10**12)}),
        ("/api/v2/phenopackets/", {"filter[sex]": "\x00"}),
    ],
)
async def test_values_postgres_cannot_hold_are_422(async_client, url, params):
    response = await async_client.get(url, params=params)
    assert response.status_code == 422, response.text
