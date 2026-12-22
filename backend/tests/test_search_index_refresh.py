"""Global search queries, the views behind them, and their refresh."""

import logging

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.search import mv_refresh
from app.search.mv_refresh import refresh_global_search_index

GLOBAL = "/api/v2/search/global"
AUTOCOMPLETE = "/api/v2/search/autocomplete"


@pytest_asyncio.fixture
async def index(db_session, admin_user):
    """Return a function that stores a record and refreshes the views.

    The views are emptied again afterwards, since they outlive the rows.
    """

    async def _store(record_id, content, *, published=True):
        content = {"id": record_id, **content}
        record = Phenopacket(
            phenopacket_id=record_id,
            phenopacket=content,
            state="draft",
            revision=1,
            created_by_id=admin_user.id,
        )
        db_session.add(record)
        await db_session.flush()
        if published:
            revision = PhenopacketRevision(
                record_id=record.id,
                revision_number=1,
                state="published",
                content_jsonb=content,
                change_reason="init",
                actor_id=admin_user.id,
                to_state="published",
            )
            db_session.add(revision)
            await db_session.flush()
            record.state = "published"
            record.head_published_revision_id = revision.id
        await db_session.commit()
        assert await refresh_global_search_index(db_session)

    yield _store
    await db_session.rollback()
    await db_session.execute(text("DELETE FROM publication_metadata"))
    await db_session.execute(text("UPDATE phenopackets SET deleted_at = now()"))
    await db_session.commit()
    assert await refresh_global_search_index(db_session)


async def _add_publication(db, pmid, title, authors="[]"):
    await db.execute(
        text(
            "INSERT INTO publication_metadata (pmid, title, authors, journal, year)"
            " VALUES (:pmid, :title, CAST(:authors AS jsonb), 'Journal', 2024)"
        ),
        {"pmid": pmid, "title": title, "authors": authors},
    )
    await db.commit()


async def _search(client, **params):
    response = await client.get(GLOBAL, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def _ids(client, **params):
    return [item["id"] for item in (await _search(client, **params))["results"]]


def _cites(pmid):
    return {"metaData": {"externalReferences": [{"id": pmid}]}}


# --- refresh ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_aggregation_views_follow_changed_data(db_session, index):
    """refresh_all_aggregation_views() must run, and must pick up new rows."""
    count = text(
        "SELECT present_count FROM mv_feature_aggregation WHERE hpo_id = 'HP:7654321'"
    )
    feature = {"type": {"id": "HP:7654321", "label": "Refresh probe"}}
    assert (await db_session.execute(count)).scalar() is None

    await index("refresh-1", {"phenotypicFeatures": [feature]})
    await db_session.execute(text("SELECT refresh_all_aggregation_views()"))
    await db_session.commit()

    assert (await db_session.execute(count)).scalar() == 1


@pytest.mark.asyncio
async def test_failed_refresh_is_reported_and_does_not_raise(
    db_session, admin_headers, async_client, monkeypatch, caplog
):
    monkeypatch.setattr(mv_refresh, "_AGGREGATIONS", "SELECT no_such_function()")
    monkeypatch.setattr(mv_refresh, "_last_refresh_time", None)

    with caplog.at_level(logging.ERROR, logger="app.search.mv_refresh"):
        assert await refresh_global_search_index(db_session) is False

    assert "aggregation views" in caplog.text
    # The cooldown must not hide the failure from the next attempt.
    assert mv_refresh._last_refresh_time is None
    # The session stays usable for the caller.
    assert (await db_session.execute(text("SELECT 1"))).scalar() == 1
    response = await async_client.post("/api/v2/search/refresh", headers=admin_headers)
    assert response.status_code == 503


# --- public evidence --------------------------------------------------------


@pytest.mark.asyncio
async def test_publication_cited_only_by_a_draft_is_hidden(
    async_client, db_session, index
):
    await _add_publication(db_session, "PMID:71", "Unpublished zebrafish cohort")
    await _add_publication(db_session, "PMID:72", "Published zebrafish cohort")
    await index("draft-1", _cites("PMID:71"), published=False)
    await index("public-1", _cites("PMID:72"))

    assert await _ids(async_client, q="zebrafish") == ["pub_PMID:72"]
    assert await _ids(async_client, q="PMID:71") == []
    suggestions = await async_client.get(AUTOCOMPLETE, params={"q": "zebraf"})
    assert [item["id"] for item in suggestions.json()["results"]] == ["pub_PMID:72"]


@pytest.mark.asyncio
async def test_excluded_disease_does_not_describe_an_individual(async_client, index):
    disease = {"term": {"id": "MONDO:1", "label": "Quuxitis"}, "excluded": True}
    await index("no-quux", {"diseases": [disease]})
    assert await _ids(async_client, q="quuxitis") == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("acmg", "status", "shown"),
    [
        ("PATHOGENIC", "CAUSATIVE", "PATHOGENIC"),
        (None, "LIKELY_PATHOGENIC", "LIKELY_PATHOGENIC"),
        ("NOT_PROVIDED", "BENIGN", "BENIGN"),
        ("NOT_PROVIDED", "CAUSATIVE", None),
        ("", None, None),
    ],
)
async def test_variant_shows_only_acmg_classes(
    async_client, index, acmg, status, shown
):
    interpretation = {
        "variationDescriptor": {"id": "var:probe", "label": "probevariant"},
        "acmgPathogenicityClassification": acmg,
    }
    genomic = {"interpretationStatus": status, "variantInterpretation": interpretation}
    await index(
        "variant-1",
        {"interpretations": [{"diagnosis": {"genomicInterpretations": [genomic]}}]},
    )

    results = (await _search(async_client, q="probevariant", type="Variant"))["results"]

    assert [item["extra_info"] for item in results] == [shown]


@pytest.mark.asyncio
async def test_index_leaves_out_text_that_responses_redact(
    async_client, db_session, index
):
    mail = "alice@clinic.test"

    def variant(descriptor):
        interpretation = {"variationDescriptor": descriptor}
        return {"genomicInterpretations": [{"variantInterpretation": interpretation}]}

    await index(
        "mail-1",
        {
            "subject": {"id": mail},
            "diseases": [
                {"term": {"label": f"told {mail}"}},
                {"term": {"label": "Quokka syndrome"}},
            ],
            "phenotypicFeatures": [{"type": {"label": f"asked {mail}"}}],
            "interpretations": [
                {"diagnosis": variant({"id": f"var:{mail}", "label": "hiddenvariant"})},
                {
                    "diagnosis": variant(
                        {
                            "id": "var:ok",
                            "label": mail,
                            "geneContext": {"symbol": "HNF1B"},
                            "expressions": [{"value": "c.1A>G"}, {"value": mail}],
                        }
                    )
                },
            ],
        },
    )

    leaks = await db_session.execute(
        text(
            "SELECT * FROM global_search_index i "
            "WHERE i::text LIKE '%@clinic%' OR i::text LIKE '%alice%'"
        )
    )
    assert leaks.all() == []
    results = (await _search(async_client, q="quokka"))["results"]
    assert [item["label"] for item in results] == ["Individual mail-1: Quokka syndrome"]
    results = (await _search(async_client, q="c.1A>G", type="Variant"))["results"]
    assert [item["label"] for item in results] == ["HNF1B:c.1A>G"]


# --- queries ----------------------------------------------------------------


@pytest_asyncio.fixture
async def catalogue(db_session, index):
    await _add_publication(
        db_session, "PMID:81", "Renal cysts in quokka", '[{"name": "Do A"}]'
    )
    await _add_publication(db_session, "PMID:82", "Quokka diabetes 50% of cases")
    await index(
        "quokka-1",
        {
            "diseases": [{"term": {"id": "MONDO:2", "label": "Quokka syndrome"}}],
            "metaData": {"externalReferences": [{"id": "PMID:81"}, {"id": "PMID:82"}]},
        },
    )


@pytest.mark.asyncio
async def test_total_follows_the_type_filter(async_client, catalogue):
    everything = await _search(async_client, q="quokka")
    publications = await _search(async_client, q="quokka", type="Publication")

    assert everything["total"] == 3
    assert publications["total"] == len(publications["results"]) == 2
    assert publications["summary"] == everything["summary"]
    assert (await _search(async_client, q="quokka", type="Nope"))["total"] == 0


@pytest.mark.asyncio
async def test_search_operators(async_client, catalogue):
    assert await _ids(async_client, q="quokka cysts -diabetes") == ["pub_PMID:81"]
    # Only a minus before a word excludes.
    assert "pub_PMID:82" in await _ids(async_client, q="cysts - diabetes")
    assert "pub_PMID:82" in await _ids(async_client, q="diabetes -50")
    assert await _ids(async_client, q='"cysts renal"') == []
    assert await _ids(async_client, q='"renal cysts"') == ["pub_PMID:81"]
    assert set(await _ids(async_client, q="cysts OR diabetes")) == {
        "pub_PMID:81",
        "pub_PMID:82",
    }


@pytest.mark.asyncio
async def test_words_are_stemmed_like_the_index(async_client, catalogue):
    assert "pub_PMID:81" in await _ids(async_client, q="cysts")
    assert "pub_PMID:81" in await _ids(async_client, q="cyst")
    # A query of English stop words only still finds names.
    assert "pub_PMID:81" in await _ids(async_client, q="Do")


@pytest.mark.asyncio
async def test_like_wildcards_are_literal(async_client, catalogue):
    assert await _ids(async_client, q="50%") == ["pub_PMID:82"]
    # Unescaped, these would match "quokka" and "Renal cysts".
    for query in ("q_okka", "n%cysts"):
        assert await _ids(async_client, q=query) == [], query


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [GLOBAL, AUTOCOMPLETE])
@pytest.mark.parametrize(
    "query",
    [
        "O'Brien",
        "a:b",
        "a & | b",
        "a\\",
        "'':*",
        "<->",
        '""',
        "p.(Arg177*)",
        "--",
        "%_",
    ],
)
async def test_any_text_is_a_safe_query(async_client, url, query):
    response = await async_client.get(url, params={"q": query})
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "params"),
    [
        (GLOBAL, {"q": "a\x00b"}),
        (AUTOCOMPLETE, {"q": "a\x00b"}),
        (GLOBAL, {"q": "ab", "type": "\x00"}),
        (GLOBAL, {"q": "ab", "page": 10**30}),
        (GLOBAL, {"q": "ab", "page": 2**62}),
        (GLOBAL, {"q": "a" * 501}),
    ],
)
async def test_invalid_input_is_422(async_client, url, params):
    response = await async_client.get(url, params=params)
    assert response.status_code == 422, response.text
