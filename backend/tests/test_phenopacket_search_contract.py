"""Behaviour of phenopacket search: paging, matching, facets and visibility."""

import base64
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.phenopackets.routers.search import result_order
from app.phenopackets.search_query import PhenopacketSearch, PhenopacketSearchFilters

URL = "/api/v2/phenopackets/search"
CYST = {"type": {"id": "HP:0000107", "label": "Renal cyst"}}
DIABETES = {"type": {"id": "HP:0000819", "label": "Diabetes mellitus"}}


def _variant(acmg=None, status=None, gene="HNF1B"):
    interpretation = {
        "variationDescriptor": {"id": "v", "geneContext": {"symbol": gene}}
    }
    if acmg:
        interpretation["acmgPathogenicityClassification"] = acmg
    genomic = {"subjectOrBiosampleId": "s", "variantInterpretation": interpretation}
    if status:
        genomic["interpretationStatus"] = status
    return {"id": "i", "diagnosis": {"genomicInterpretations": [genomic]}}


@pytest_asyncio.fixture
async def publish(db_session, admin_user):
    """Return a function that stores a published record, newer than the last."""
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    stored = 0

    async def _publish(
        record_id, *, features=(), sex="FEMALE", created_at=None, **extra
    ):
        nonlocal stored
        stored += 1
        content = {
            "id": record_id,
            "subject": {"id": f"proband-{record_id}", "sex": sex},
            "phenotypicFeatures": list(features),
            "metaData": {"createdBy": "curation-pipeline"},
            **extra,
        }
        record = Phenopacket(
            phenopacket_id=record_id,
            phenopacket=content,
            state="draft",
            revision=1,
            created_by_id=admin_user.id,
            created_at=created_at or start + timedelta(days=stored),
        )
        db_session.add(record)
        await db_session.flush()
        revision = PhenopacketRevision(
            record_id=record.id,
            revision_number=1,
            state="published",
            content_jsonb=content,
            change_reason="init",
            actor_id=admin_user.id,
            to_state="published",
            is_head_published=True,
        )
        db_session.add(revision)
        await db_session.flush()
        record.state = "published"
        record.head_published_revision_id = revision.id
        await db_session.commit()
        return record

    return _publish


async def _ids(client, headers=None, **params):
    response = await client.get(URL, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["data"]]


async def _facets(client, headers=None, **params):
    response = await client.get(f"{URL}/facets", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return {
        name: {item["value"]: item["count"] for item in items}
        for name, items in response.json()["facets"].items()
    }


async def _walk(client, link, rel="next"):
    """Follow the links and return the ids of every page."""
    pages = []
    while link:
        response = await client.get(link)
        assert response.status_code == 200, response.text
        pages.append([item["id"] for item in response.json()["data"]])
        assert len(pages) < 20, "next links never end"
        link = response.json()["links"].get(rel)
    return pages


async def _walk_back(client, link):
    return await _walk(client, link, rel="prev")


# --- offset paging ----------------------------------------------------------


@pytest.mark.asyncio
async def test_page_number_returns_totals_of_all_matches(async_client, publish):
    for number in range(5):
        await publish(f"cyst-{number}", features=[CYST])
    await publish("other", features=[DIABETES])

    body = (
        await async_client.get(
            URL,
            params={"hpo_id": "HP:0000107", "page[number]": 3, "page[size]": 2},
        )
    ).json()

    assert body["meta"]["page"] == {
        "currentPage": 3,
        "pageSize": 2,
        "totalPages": 3,
        "totalRecords": 5,
    }
    # Newest first, so the last page holds the oldest record.
    assert [item["id"] for item in body["data"]] == ["cyst-0"]


@pytest.mark.asyncio
async def test_sort_fields_of_the_list_endpoint_are_accepted(async_client, publish):
    await publish("s-1", features=[CYST, DIABETES], sex="MALE")
    await publish("s-2", features=[CYST], interpretations=[_variant(status="VUS")])
    await publish("s-3", features=[], sex="FEMALE")

    async def order(sort):
        return await _ids(async_client, sort=sort, **{"page[number]": 1})

    assert await order("created_at") == ["s-1", "s-2", "s-3"]
    assert await order("-subject_id") == ["s-3", "s-2", "s-1"]
    assert await order("features_count") == ["s-3", "s-2", "s-1"]
    assert (await order("-has_variant"))[0] == "s-2"
    assert (await order("-subject_sex"))[0] == "s-1"


@pytest.mark.asyncio
async def test_has_variants_filter(async_client, publish):
    await publish("with", interpretations=[_variant(status="VUS")])
    await publish("without")

    assert await _ids(async_client, has_variants="true") == ["with"]
    assert await _ids(async_client, has_variants="false") == ["without"]


@pytest.mark.asyncio
async def test_ids_only_returns_only_ids_and_allows_large_pages(async_client, publish):
    await publish("slim", features=[CYST])
    params = {"ids_only": "true", "page[size]": 1000, "page[number]": 1}

    response = await async_client.get(URL, params=params)

    assert response.status_code == 200
    assert response.json()["data"][0]["attributes"] == {"id": "slim"}
    del params["ids_only"]
    assert (await async_client.get(URL, params=params)).status_code == 422
    params |= {"ids_only": "true", "page[size]": 1001}
    assert (await async_client.get(URL, params=params)).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"page[number]": 10**30}, 422),
        ({"page[number]": 0}, 422),
        ({"q": "a\x00b"}, 422),
        ({"hpo_id": "\x00"}, 422),
        ({"sort": "created_at"}, 400),
        ({"sort": "nonsense", "page[number]": 1}, 400),
        ({"page[number]": 1, "page[after]": "abc"}, 400),
        ({"page[after]": "abc", "page[before]": "abc"}, 400),
    ],
)
async def test_invalid_requests_are_client_errors(async_client, params, status):
    response = await async_client.get(URL, params=params)
    assert response.status_code == status, response.text


# --- cursor paging ----------------------------------------------------------


@pytest_asyncio.fixture
async def ranked(publish):
    """Records whose relevance for 'cyst' is unrelated to their age."""
    repeats = [1, 4, 2, 5, 1, 3, 2]
    for number, count in enumerate(repeats):
        feature = {**CYST, "description": "cyst " * count}
        await publish(f"r-{number}", features=[feature] * count)
    return {f"r-{number}" for number in range(len(repeats))}


@pytest.mark.asyncio
async def test_cursor_walk_by_relevance_returns_every_record_once(async_client, ranked):
    pages = await _walk(async_client, f"{URL}?q=cyst&page[size]=2")

    seen = [record_id for page in pages for record_id in page]
    assert len(seen) == len(ranked)
    assert set(seen) == ranked
    assert seen == await _ids(async_client, q="cyst", **{"page[size]": 100})


@pytest_asyncio.fixture
async def tied(publish):
    """Records that no ordering but the one by id can tell apart."""
    now = datetime(2024, 6, 1, tzinfo=timezone.utc)
    ids = {f"tie-{number}" for number in range(9)}
    for record_id in ids:
        await publish(
            record_id,
            features=[CYST],
            created_at=now,
            subject={"id": "same", "sex": "FEMALE"},
        )
    return ids


@pytest.mark.asyncio
@pytest.mark.parametrize("ids_only", ["true", "false"])
@pytest.mark.parametrize("q", [None, "cyst"])
async def test_ties_are_neither_skipped_nor_repeated_by_cursor(
    async_client, tied, q, ids_only
):
    params = {"page[size]": 2, "ids_only": ids_only} | ({"q": q} if q else {})
    first = (await async_client.get(URL, params=params)).json()
    pages = [[i["id"] for i in first["data"]]]
    pages += await _walk(async_client, first["links"]["next"])

    seen = [record_id for page in pages for record_id in page]
    assert len(seen) == len(tied)
    assert set(seen) == tied

    # And back again from the last page.
    last = (await async_client.get(URL, params=params)).json()
    while last["links"].get("next"):
        last = (await async_client.get(last["links"]["next"])).json()
    back = (await _walk_back(async_client, last["links"]["prev"]))[::-1]
    assert back == pages[:-1]


@pytest.mark.asyncio
@pytest.mark.parametrize("ids_only", ["true", "false"])
@pytest.mark.parametrize("q", [None, "cyst"])
@pytest.mark.parametrize(
    "sort",
    [
        None,
        "created_at",
        "-created_at",
        "subject_id",
        "-subject_sex",
        "features_count",
        "-has_variant",
        "subject_id,-features_count",
    ],
)
async def test_ties_are_neither_skipped_nor_repeated_by_page_number(
    async_client, tied, sort, q, ids_only
):
    params = {"page[size]": 2, "ids_only": ids_only}
    params |= {k: v for k, v in {"sort": sort, "q": q}.items() if v}
    seen = []
    for number in range(1, 6):
        seen += await _ids(async_client, **params, **{"page[number]": number})
    assert len(seen) == len(tied)
    assert set(seen) == tied


@pytest.mark.parametrize("sort", [None, "created_at", "subject_id", "-has_variant"])
@pytest.mark.parametrize("q", [None, "cyst"])
def test_every_order_ends_in_the_record_id(q, sort):
    """The result of ties is up to the planner, so check the statement itself."""
    search = PhenopacketSearch(PhenopacketSearchFilters(q=q), is_curator=False)
    last = result_order(search, sort)[-1]
    assert last.element.compare(Phenopacket.__table__.c.id)


@pytest.mark.asyncio
async def test_previous_link_returns_the_previous_page(async_client, ranked):
    first = (await async_client.get(f"{URL}?q=cyst&page[size]=3")).json()
    second = (await async_client.get(first["links"]["next"])).json()
    back = (await async_client.get(second["links"]["prev"])).json()

    assert [i["id"] for i in back["data"]] == [i["id"] for i in first["data"]]


@pytest.mark.asyncio
async def test_links_keep_every_filter(async_client, publish):
    for number in range(3):
        await publish(
            f"neg-{number}",
            features=[{**CYST, "excluded": True}],
            interpretations=[_variant(status="VUS")],
        )
    params = {
        "hpo_id": "HP:0000107",
        "include_excluded": "true",
        "has_variants": "true",
        "ids_only": "true",
        "page[size]": 1,
    }

    first = (await async_client.get(URL, params=params)).json()

    query = parse_qs(urlsplit(first["links"]["next"]).query)
    for name in ("hpo_id", "include_excluded", "has_variants", "ids_only"):
        assert query[name] == [params[name]]
    assert len(await _walk(async_client, first["links"]["next"])) == 2


def _encode(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cursor",
    [
        "not-base64!",
        _encode([1]),
        _encode({}),
        _encode({"id": 5, "created_at": "2024-01-01T00:00:00+00:00"}),
        _encode({"id": "x", "created_at": 7}),
        _encode(
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "created_at": "0001-01-01T00:00:00+14:00",
            }
        ),
        # Valid without a query, but holds no relevance.
        _encode(
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "created_at": "2024-01-01T00:00:00+00:00",
            }
        ),
        _encode(
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "created_at": "2024-01-01T00:00:00+00:00",
                "rank": float("nan"),
            }
        ),
        _encode(
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "created_at": "2024-01-01T00:00:00+00:00",
                "rank": 10**400,
            }
        ),
    ],
)
async def test_malformed_cursor_is_400(async_client, cursor):
    response = await async_client.get(URL, params={"q": "cyst", "page[after]": cursor})
    assert response.status_code == 400, response.text


# --- matching ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "json_key",
    ["subject", "phenotypicFeatures", "excluded", "metaData", "NOT_PROVIDED", "false"],
)
async def test_text_search_ignores_json_structure(async_client, publish, json_key):
    await publish(
        "rec",
        features=[{**CYST, "excluded": False}],
        interpretations=[_variant("NOT_PROVIDED", "UNKNOWN_STATUS")],
    )
    assert await _ids(async_client, q=json_key) == []


@pytest.mark.asyncio
async def test_text_search_finds_curated_text(async_client, publish):
    await publish(
        "rec",
        features=[CYST],
        interpretations=[_variant(status="VUS")],
        diseases=[{"term": {"id": "MONDO:0011593", "label": "RCAD syndrome"}}],
        metaData={
            "externalReferences": [{"id": "PMID:123", "description": "Bellanne study"}]
        },
    )
    for query in (
        "cysts",
        "HP:0000107",
        "hnf1b",
        "rcad",
        "Bellanne",
        "PMID:123",
        "proband-rec",
    ):
        assert await _ids(async_client, q=query) == ["rec"], query


def _term(label):
    return {"id": f"HP:{sum(map(ord, label)):07d}", "label": label}


_FULL_FEATURE = {
    "type": _term("Renal cyst"),
    "description": "Seen on ultrasound",
    "modifiers": [_term("Bilateral")],
    "severity": _term("Moderate"),
    "onset": {"ontologyClass": _term("Antenatal onset")},
    "evidence": [{"reference": {"id": "PMID:777"}}],
}
_FULL_RECORD = {
    "metaData": {
        "externalReferences": [{"id": "PMID:888", "reference": "case_series"}]
    },
    "subject": {"id": "42", "sex": "FEMALE", "alternateIds": ["Patient12", "II-12"]},
    "diseases": [
        {
            "term": _term("RCAD syndrome"),
            "onset": {"ontologyClass": _term("Neonatal onset")},
            "diseaseStage": [_term("Advanced stage")],
        }
    ],
    "measurements": [
        {
            "assay": _term("Serum magnesium"),
            "value": {"ontologyClass": _term("Decreased")},
        }
    ],
    "interpretations": [
        {
            "diagnosis": {
                "genomicInterpretations": [
                    {
                        "interpretationStatus": "CAUSATIVE",
                        "variantInterpretation": {
                            "acmgPathogenicityClassification": "LIKELY_PATHOGENIC",
                            "extensions": [
                                {
                                    "name": "classification_criteria",
                                    "value": {"criteria": "PVS1, PM2"},
                                }
                            ],
                            "variationDescriptor": {
                                "id": "var:HNF1B:17:1-2:DEL",
                                "label": "1.4Mb del",
                                "description": "17q12 microdeletion, splice site",
                                "structuralType": {
                                    "id": "SO:0000159",
                                    "label": "deletion",
                                },
                                "molecularConsequences": [_term("SNV")],
                                "allelicState": _term("heterozygous"),
                                "extensions": [
                                    {
                                        "name": "vep_annotation",
                                        "value": {
                                            "most_severe_consequence": (
                                                "splice_donor_variant"
                                            )
                                        },
                                    }
                                ],
                            },
                        },
                    }
                ]
            }
        }
    ],
}


@pytest.mark.asyncio
async def test_text_search_covers_what_the_record_page_shows(
    async_client, publish, curator_headers
):
    await publish("full", features=[_FULL_FEATURE], **_FULL_RECORD)
    await publish("other", features=[DIABETES], sex="MALE")

    for query in (
        "Patient12",
        "II-12",
        "female",
        "ultrasound",
        "bilateral renal cyst",
        "moderate",
        "antenatal",
        "neonatal",
        "PMID:777",
        "PMID:888",
        "case series",
        "advanced stage",
        "serum magnesium decreased",
        "deletion",
        "17q12 microdeletion",
        "splice site",
        "splice donor",
        "SNV",
        "SO:0000159",
        "heterozygous",
        "likely pathogenic",
        "causative",
        "PVS1",
        "var:HNF1B",
    ):
        assert await _ids(async_client, q=query) == ["full"], query
        assert await _ids(async_client, curator_headers, q=query) == ["full"], query


@pytest.mark.asyncio
async def test_details_of_an_excluded_feature_are_not_searched(async_client, publish):
    await publish("absent", features=[{**_FULL_FEATURE, "excluded": True}])
    for query in ("bilateral", "moderate", "antenatal", "ultrasound", "PMID:777"):
        assert await _ids(async_client, q=query) == [], query


@pytest.mark.asyncio
async def test_text_that_responses_redact_is_neither_found_nor_listed(
    async_client, publish
):
    mail = "alice@clinic.test"
    interpretation = _variant("PATHOGENIC", gene=mail)
    descriptor = interpretation["diagnosis"]["genomicInterpretations"][0][
        "variantInterpretation"
    ]["variationDescriptor"]
    descriptor["description"] = f"asked {mail}"
    await publish(
        "rec",
        features=[
            {"type": {"id": "HP:1", "label": f"told {mail}"}},
            {"type": {"id": mail, "label": "x"}, "modifiers": [{"label": mail}]},
        ],
        subject={"id": "s", "sex": mail, "alternateIds": [mail]},
        interpretations=[interpretation],
    )

    for query in ("alice", mail, "clinic.test", "asked", "told"):
        assert await _ids(async_client, q=query) == [], query
    facets = await async_client.get(f"{URL}/facets")
    assert mail not in facets.text
    facets = facets.json()["facets"]
    assert facets["genes"] == []
    # The term itself is public; its id stands in for the hidden label.
    assert facets["phenotypes"] == [{"value": "HP:1", "label": "HP:1", "count": 1}]


@pytest.mark.asyncio
async def test_only_minus_before_a_word_or_phrase_excludes(async_client, publish):
    def reported(text):
        interpretation = _variant(status="VUS")
        interpretation["diagnosis"]["genomicInterpretations"][0][
            "variantInterpretation"
        ]["variationDescriptor"]["description"] = text
        return [interpretation]

    await publish("intron", interpretations=reported("IVS4 -2A>G"))
    await publish("both", features=[CYST, DIABETES])
    await publish("cyst", features=[CYST])

    assert await _ids(async_client, q="IVS4 -2A>G") == ["intron"]
    assert await _ids(async_client, q="cyst - diabetes") == ["both"]
    assert await _ids(async_client, q="diabetes cyst -") == ["both"]
    assert await _ids(async_client, q="cyst -diabetes") == ["cyst"]
    assert await _ids(async_client, q='cyst -"diabetes mellitus"') == ["cyst"]


@pytest.mark.asyncio
async def test_excluded_feature_is_not_found_by_text(async_client, publish):
    await publish("absent", features=[{**CYST, "excluded": True}])
    await publish("present", features=[CYST])
    assert await _ids(async_client, q="renal cyst") == ["present"]


@pytest.mark.asyncio
async def test_hpo_match_needs_a_present_feature_with_that_id(async_client, publish):
    """A present feature of another type must not rescue an excluded match."""
    await publish("absent", features=[{**CYST, "excluded": True}, DIABETES])
    assert await _ids(async_client, hpo_id="HP:0000107") == []


@pytest.mark.asyncio
async def test_query_operators(async_client, publish):
    await publish("both", features=[CYST, DIABETES])
    await publish("cyst", features=[CYST])
    await publish("diabetes", features=[DIABETES])

    assert await _ids(async_client, q="cyst -diabetes") == ["cyst"]
    assert set(await _ids(async_client, q="cyst OR diabetes")) == {
        "both",
        "cyst",
        "diabetes",
    }
    assert await _ids(async_client, q='"cyst renal"') == []
    assert await _ids(async_client, q="o'brien & | !( :*") == []


@pytest.mark.asyncio
async def test_pmid_with_and_without_prefix(async_client, publish):
    await publish("rec", metaData={"externalReferences": [{"id": "PMID:123"}]})
    for pmid in ("123", "PMID:123", " pmid:123 "):
        assert await _ids(async_client, pmid=pmid) == ["rec"]


# --- visibility -------------------------------------------------------------


@pytest.mark.asyncio
async def test_text_search_follows_the_content_the_caller_sees(
    async_client, clone_in_progress_record, curator_headers
):
    record_id = clone_in_progress_record["record"].phenopacket_id

    assert await _ids(async_client, q="published-subject") == [record_id]
    assert await _ids(async_client, q="LEAKED-DRAFT-SUBJECT") == []
    assert await _ids(async_client, curator_headers, q="LEAKED-DRAFT-SUBJECT") == [
        record_id
    ]
    assert await _ids(async_client, curator_headers, q="published-subject") == []


@pytest.mark.asyncio
async def test_curator_and_public_agree_on_published_records(
    async_client, publish, curator_headers
):
    await publish("absent", features=[{**CYST, "excluded": True}])
    await publish("present", features=[CYST], sex="MALE")

    for params in ({"q": "cyst"}, {"q": "excluded"}, {"sex": "MALE"}):
        assert await _ids(async_client, **params) == await _ids(
            async_client, curator_headers, **params
        )


# --- facets -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_facets_count_the_records_that_search_returns(async_client, publish):
    await publish("a", features=[CYST, CYST], interpretations=[_variant("PATHOGENIC")])
    await publish(
        "b",
        features=[{**CYST, "excluded": True}, DIABETES],
        sex="MALE",
        interpretations=[_variant(status="PATHOGENIC")],
    )
    await publish("e2e-c", features=[CYST])

    facets = await _facets(async_client)

    assert facets == {
        "sex": {"FEMALE": 1, "MALE": 1},
        "hasVariants": {True: 2},
        # The legacy interpretationStatus counts as the classification.
        "pathogenicity": {"PATHOGENIC": 2},
        "genes": {"HNF1B": 2},
        "phenotypes": {"HP:0000107": 1, "HP:0000819": 1},
    }
    for term, count in facets["phenotypes"].items():
        assert len(await _ids(async_client, hpo_id=term)) == count

    with_excluded = await _facets(async_client, include_excluded="true")
    assert with_excluded["phenotypes"]["HP:0000107"] == 2


@pytest.mark.asyncio
async def test_only_acmg_classes_count_as_pathogenicity(async_client, publish):
    await publish("placeholder", interpretations=[_variant("NOT_PROVIDED")])
    await publish("contribution", interpretations=[_variant(status="CAUSATIVE")])
    await publish("empty", interpretations=[_variant("", "")])
    await publish(
        "legacy", interpretations=[_variant("NOT_PROVIDED", "LIKELY_PATHOGENIC")]
    )
    await publish("typed", interpretations=[_variant("PATHOGENIC", "CAUSATIVE")])

    facets = await _facets(async_client)

    assert facets["pathogenicity"] == {"PATHOGENIC": 1, "LIKELY_PATHOGENIC": 1}
    assert facets["hasVariants"] == {True: 5}


@pytest.mark.asyncio
async def test_facets_apply_filters_but_sex_offers_alternatives(async_client, publish):
    await publish("f", features=[CYST], sex="FEMALE")
    await publish("m", features=[CYST], sex="MALE")
    await publish("d", features=[DIABETES], sex="MALE")

    facets = await _facets(async_client, q="cyst", sex="MALE")

    assert facets["sex"] == {"FEMALE": 1, "MALE": 1}
    assert facets["phenotypes"] == {"HP:0000107": 1}
    assert facets["hasVariants"] == {False: 1}


@pytest.mark.asyncio
async def test_facets_do_not_reveal_unpublished_edits(
    async_client, clone_in_progress_record, curator_headers
):
    assert (await _facets(async_client))["sex"] == {"FEMALE": 1}
    # The curator's draft has no sex any more.
    assert (await _facets(async_client, curator_headers))["sex"] == {None: 1}
