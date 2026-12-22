"""Paging contract of the list tools: everything can be read, nothing twice.

Every test walks ``next_offset`` to the end against a backend that pages like the
real one, so a wrong ``has_more`` or a gap after budget trimming shows up as a
missing or repeated record.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
import respx
from fastmcp import FastMCP

from hnf1b_mcp.client.api_client import ApiClient
from hnf1b_mcp.config import char_budget
from hnf1b_mcp.services.errors import McpToolError
from hnf1b_mcp.services.individuals import get_individual, get_individuals
from hnf1b_mcp.services.publications import (
    get_publication_citing_individuals,
    list_publications,
)
from hnf1b_mcp.services.shaping import apply_budget
from hnf1b_mcp.services.variants import search_variants
from hnf1b_mcp.tools.individuals import register

from .backend_shapes import batch, citing, listing, record, term_search

BASE = "http://api.test/api/v2"
IDS = [f"pp-{i:04d}" for i in range(130)]


def _rich(pp_id: str) -> dict[str, Any]:
    """Return a record with enough phenotypes to overflow a compact page."""
    return record(
        pp_id,
        phenotypicFeatures=[
            {"type": {"id": f"HP:{n:07d}", "label": f"Feature number {n}"}}
            for n in range(12)
        ],
        metaData={"externalReferences": [{"id": f"PMID:{int(pp_id[3:]) % 7}"}]},
    )


RECORDS = [_rich(i) for i in IDS]
PUBLICATIONS = [
    {"pmid": str(n), "title": f"Paper {n}", "authors": "Doe J", "year": 2000 + n}
    for n in range(7)
]


async def _walk(
    page: Callable[[int], Awaitable[dict[str, Any]]], key: str
) -> list[dict[str, Any]]:
    """Follow ``next_offset`` to the end and return every record."""
    seen: list[dict[str, Any]] = []
    offset: int | None = 0
    while offset is not None:
        result = await page(offset)
        assert result["offset"] == offset
        assert result["returned"] == len(result[key])
        assert result["has_more"] is (offset + len(result[key]) < result["total"])
        seen.extend(result[key])
        offset = result["next_offset"]
    return seen


@pytest.fixture
def backend() -> Any:
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/phenopackets/").mock(
            side_effect=listing([r["phenopacket"] for r in RECORDS])
        )
        router.get(f"{BASE}/phenopackets/batch").mock(
            side_effect=batch(list(reversed(RECORDS)))
        )
        router.get(f"{BASE}/publications/").mock(side_effect=listing(PUBLICATIONS))
        yield router


def _ids(records: list[dict[str, Any]]) -> list[str]:
    return [r["phenopacket_id"] for r in records]


async def test_stubs_use_the_id_only_search(backend: respx.MockRouter) -> None:
    search = backend.get(f"{BASE}/phenopackets/search").mock(
        side_effect=listing([{"id": i, "attributes": {"id": i}} for i in IDS])
    )
    client = ApiClient(base_url=BASE)
    seen = await _walk(
        lambda offset: get_individuals(
            client, page_size=40, offset=offset, response_mode="full"
        ),
        "individuals",
    )
    await client.aclose()
    assert _ids(seen) == IDS
    assert search.calls[0].request.url.params["ids_only"] == "true"
    assert not backend.get(f"{BASE}/phenopackets/").called


async def test_stubs_fall_back_when_search_cannot_page(
    backend: respx.MockRouter,
) -> None:
    backend.get(f"{BASE}/phenopackets/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [r["phenopacket"] for r in RECORDS[:20]],
                "meta": {"page": {"pageSize": 20, "hasNextPage": True}},
            },
        )
    )
    client = ApiClient(base_url=BASE)
    seen = await _walk(
        lambda offset: get_individuals(client, page_size=50, offset=offset),
        "individuals",
    )
    await client.aclose()
    assert _ids(seen) == IDS
    assert set(seen[0]) == {"phenopacket_id", "uri"}


async def test_stub_page_loads_no_more_than_the_answer_can_hold(
    backend: respx.MockRouter,
) -> None:
    ids = [str(i) for i in range(900)]
    search = backend.get(f"{BASE}/phenopackets/search").mock(
        side_effect=listing([{"id": i, "attributes": {"id": i}} for i in ids])
    )
    client = ApiClient(base_url=BASE)
    result = await get_individuals(client, page_size=1000)
    seen = await _walk(
        lambda offset: get_individuals(client, page_size=1000, offset=offset),
        "individuals",
    )
    await client.aclose()
    assert result["page_size"] == 1000
    assert result["_dropped"]["dropped_records"] > 0  # the budget still decides
    assert search.calls[0].request.url.params["page[size]"] == "240"
    assert _ids(seen) == ids


async def test_expand_reads_everything_without_a_request_per_record(
    backend: respx.MockRouter,
) -> None:
    client = ApiClient(base_url=BASE)
    first = await get_individuals(client, page_size=50, expand=True)
    assert first["_dropped"]["dropped_records"] > 0  # the trimmed case is covered
    seen = await _walk(
        lambda offset: get_individuals(
            client, page_size=50, offset=offset, expand=True
        ),
        "individuals",
    )
    await client.aclose()
    assert _ids(seen) == IDS
    assert all(len(r["phenotypic_features"]) == 12 for r in seen)
    assert {c.request.url.path for c in backend.calls} == {"/api/v2/phenopackets/"}


async def test_batch_pages_and_goes_out_in_chunks(backend: respx.MockRouter) -> None:
    client = ApiClient(base_url=BASE)
    seen = await _walk(
        lambda offset: get_individuals(client, ids=IDS, offset=offset), "individuals"
    )
    await client.aclose()
    assert _ids(seen) == IDS
    sizes = {
        len(c.request.url.params["phenopacket_ids"].split(",")) for c in backend.calls
    }
    assert sizes == {100, 30}


async def test_batch_id_limit(backend: respx.MockRouter) -> None:
    client = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc:
        await get_individuals(client, ids=[str(i) for i in range(201)])
    await client.aclose()
    assert exc.value.code == "invalid_input"
    assert not backend.calls


@pytest.mark.parametrize("page_size", [0, -1])
async def test_nonsense_page_size_is_refused(page_size: int) -> None:
    client = ApiClient(base_url=BASE)
    for call in (get_individuals, list_publications, search_variants):
        with pytest.raises(McpToolError) as exc:
            await call(client, page_size=page_size)  # type: ignore[operator]
        assert exc.value.details["argument"] == "page_size"
        with pytest.raises(McpToolError) as exc:
            await call(client, offset=-1)  # type: ignore[operator]
        assert exc.value.details["argument"] == "offset"
    await client.aclose()


async def test_expand_page_size_is_capped(backend: respx.MockRouter) -> None:
    client = ApiClient(base_url=BASE)
    result = await get_individuals(client, page_size=100_000, expand=True)
    await client.aclose()
    assert result["page_size"] == 100
    assert backend.calls[0].request.url.params["page[size]"] == "100"


async def test_offset_past_the_end_is_empty_not_endless(
    backend: respx.MockRouter,
) -> None:
    client = ApiClient(base_url=BASE)
    result = await get_individuals(client, offset=5_000, expand=True)
    await client.aclose()
    assert result["individuals"] == []
    assert result["has_more"] is False
    assert result["next_offset"] is None


async def test_deduped_publications_match_the_returned_records(
    backend: respx.MockRouter,
) -> None:
    client = ApiClient(base_url=BASE)
    result = await get_individuals(
        client, ids=IDS[:60], dedupe_publications=True, response_mode="minimal"
    )
    await client.aclose()
    cited = {ref for r in result["individuals"] for ref in r["publication_refs"]}
    assert {p["pmid"] for p in result["publications"]} == cited
    result.pop("_dropped")
    result.pop("_meta", None)
    assert len(json.dumps(result)) <= char_budget("minimal")


@pytest.mark.parametrize("kwargs", [{"ids": IDS[:3]}, {"expand": True}])
@pytest.mark.parametrize("dedupe", [True, False])
async def test_lists_carry_verified_citations(
    backend: respx.MockRouter, kwargs: dict[str, Any], dedupe: bool
) -> None:
    client = ApiClient(base_url=BASE)
    result = await get_individuals(
        client,
        **kwargs,
        page_size=3,
        dedupe_publications=dedupe,
        response_mode="standard",
    )
    await client.aclose()
    pubs = (
        result["publications"]
        if dedupe
        else [p for r in result["individuals"] for p in r["publications"]]
    )
    assert pubs
    assert {p["date_confidence"] for p in pubs} == {"verified"}
    assert all("Doe J" in p["recommended_citation"] for p in pubs)


async def test_citation_lookup_failure_is_disclosed(backend: respx.MockRouter) -> None:
    backend.get(f"{BASE}/publications/").mock(return_value=httpx.Response(503))
    client = ApiClient(base_url=BASE)
    result = await get_individuals(client, ids=IDS[:2], response_mode="standard")
    await client.aclose()
    assert len(result["individuals"]) == 2
    assert "citation_note" in result["_meta"]


async def test_fields_select_from_the_whole_record(backend: respx.MockRouter) -> None:
    client = ApiClient(base_url=BASE)
    result = await get_individuals(
        client, ids=IDS[:2], fields=["publications", "bogus"], response_mode="minimal"
    )
    listed = await get_individuals(client, page_size=2, fields=["subject"])
    await client.aclose()
    assert set(result["individuals"][0]) == {"phenopacket_id", "uri", "publications"}
    assert result["_meta"]["unknown_fields"] == ["bogus"]
    assert "publications" in result["_meta"]["available_fields"]
    # Naming a content field when listing yields content, not bare stubs.
    assert listed["individuals"][0]["subject"]["sex"] == "MALE"


# ---------------------------------------------------------------------------
# Cohorts
# ---------------------------------------------------------------------------


async def _find(client: ApiClient, **arguments: Any) -> dict[str, Any]:
    mcp: FastMCP = FastMCP("test")
    register(mcp, client)
    result = await mcp.call_tool(
        "hnf1b_find_individuals_by_phenotype",
        {"hpo_ids": ["HP:0000107"], **arguments},
    )
    assert result.structured_content is not None
    return result.structured_content


@pytest.mark.parametrize("supports_ids_only", [True, False])
async def test_whole_cohort_can_be_read(
    backend: respx.MockRouter, supports_ids_only: bool
) -> None:
    search = backend.get(f"{BASE}/phenopackets/search").mock(
        side_effect=term_search(
            {"HP:0000107": IDS}, supports_ids_only=supports_ids_only
        )
    )
    client = ApiClient(base_url=BASE)
    seen = await _walk(
        lambda offset: _find(client, page_size=50, offset=offset), "individuals"
    )
    await client.aclose()
    assert _ids(seen) == IDS
    first = search.calls[0].request.url.params
    assert (first["ids_only"], first["page[size]"]) == ("true", "1000")


async def test_cohort_skips_ids_that_vanished(backend: respx.MockRouter) -> None:
    ids = ["gone-1", *IDS[:5], "gone-2"]
    backend.get(f"{BASE}/phenopackets/search").mock(
        side_effect=term_search({"HP:0000107": ids})
    )
    client = ApiClient(base_url=BASE)
    first = await _find(client, page_size=3)
    second = await _find(client, page_size=3, offset=first["next_offset"])
    third = await _find(client, page_size=3, offset=second["next_offset"])
    await client.aclose()
    returned = [r for p in (first, second, third) for r in p["individuals"]]
    assert _ids(returned) == IDS[:5]
    assert third["has_more"] is False


@pytest.mark.parametrize("hpo_ids", [[], [f"HP:{i:07d}" for i in range(21)]])
async def test_number_of_hpo_terms_is_limited(hpo_ids: list[str]) -> None:
    client = ApiClient(base_url=BASE)
    result = await _find(client, hpo_ids=hpo_ids)
    await client.aclose()
    assert result["error"]["code"] == "invalid_input"
    assert result["error"]["field"] == "hpo_ids"


# ---------------------------------------------------------------------------
# Publications and variants
# ---------------------------------------------------------------------------


async def test_all_publications_can_be_read() -> None:
    rows = [
        {
            "pmid": str(n),
            "title": f"Paper {n}",
            "authors": "Doe J",
            "year": 2020,
            "abstract": "word " * 300,
        }
        for n in range(90)
    ]
    client = ApiClient(base_url=BASE)
    with respx.mock:
        respx.get(f"{BASE}/publications/").mock(side_effect=listing(rows))
        seen = await _walk(
            lambda offset: list_publications(
                client, page_size=40, offset=offset, response_mode="standard"
            ),
            "publications",
        )
    await client.aclose()
    assert [p["pmid"] for p in seen] == [r["pmid"] for r in rows]


async def test_citing_total_is_the_true_count() -> None:
    ids = [f"pp-{i}" for i in range(1_200)]
    client = ApiClient(base_url=BASE)
    with respx.mock:
        route = respx.get(f"{BASE}/phenopackets/by-publication/1").mock(
            side_effect=citing(ids)
        )
        sample = await get_publication_citing_individuals(client, "1")
        assert route.calls[0].request.url.params["limit"] == "10"
        everything: list[str] = []
        offset: int | None = 0
        while offset is not None:
            part = await get_publication_citing_individuals(
                client,
                "1",
                include_citing_individuals=True,
                offset=offset,
                response_mode="minimal",
            )
            everything.extend(part["citing_individuals"])
            offset = part["next_offset"]
    await client.aclose()
    assert sample["total"] == sample["_meta"]["citing_individuals_total"] == 1_200
    assert len(sample["citing_individuals"]) == 10
    assert everything == ids


VARIANTS = [
    {
        "simple_id": f"Var{n}",
        "variant_id": f"ga4gh:VA.{n:032d}",
        "label": f"NM_000458.4:c.{n}A>G",
        "gene_symbol": "HNF1B",
        "structural_type": "SNV",
        "pathogenicity": "PATHOGENIC",
        "phenopacket_count": 1,
        "molecular_consequence": "Missense",
    }
    for n in range(700)
]


@pytest.mark.parametrize("page_size", [500, 33])
async def test_all_variants_can_be_read_within_budget(page_size: int) -> None:
    client = ApiClient(base_url=BASE)

    async def page(offset: int) -> dict[str, Any]:
        result = await search_variants(client, page_size=page_size, offset=offset)
        visible = {k: v for k, v in result.items() if not k.startswith("_")}
        assert len(json.dumps(visible)) <= char_budget("compact")
        return result

    with respx.mock:
        respx.get(f"{BASE}/phenopackets/aggregate/all-variants").mock(
            side_effect=listing(VARIANTS, max_size=500)
        )
        seen = await _walk(page, "variants")
    await client.aclose()
    assert [v["simple_id"] for v in seen] == [v["simple_id"] for v in VARIANTS]


async def test_variant_page_numbers_still_work() -> None:
    client = ApiClient(base_url=BASE)
    with respx.mock:
        respx.get(f"{BASE}/phenopackets/aggregate/all-variants").mock(
            side_effect=listing(VARIANTS, max_size=500)
        )
        result = await search_variants(client, page=3, page_size=10)
        with pytest.raises(McpToolError):
            await search_variants(client, page=0)
    await client.aclose()
    assert (result["page"], result["offset"]) == (3, 20)
    assert result["variants"][0]["simple_id"] == "Var20"


def test_trimming_a_long_list_takes_linear_time() -> None:
    payload = {"rows": [{"n": i, "text": "x" * 50} for i in range(20_000)]}
    started = time.perf_counter()
    shaped, dropped = apply_budget(payload, 40_000, ["rows"])
    # Re-serialising the list per dropped row took minutes at this size.
    assert time.perf_counter() - started < 2.0
    assert dropped is not None
    assert len(json.dumps(shaped)) <= 40_000
    one_more = {"rows": payload["rows"][: len(shaped["rows"]) + 1]}
    assert len(json.dumps(one_more)) > 40_000


async def test_fields_switched_off_by_a_flag_are_reported(
    backend: respx.MockRouter,
) -> None:
    backend.get(f"{BASE}/phenopackets/pp-1").mock(
        return_value=httpx.Response(200, json=record("pp-1"))
    )
    client = ApiClient(base_url=BASE)
    result = await get_individual(
        client, "pp-1", fields=["variants", "subject"], include_variants=False
    )
    await client.aclose()
    assert "variants" not in result
    assert result["_meta"]["omitted_fields"] == ["variants"]


@pytest.mark.parametrize(
    ("acmg", "status", "expected"),
    [
        ("BENIGN", "PATHOGENIC", "BENIGN"),
        (None, "PATHOGENIC", "PATHOGENIC"),
        ("NOT_PROVIDED", "LIKELY_BENIGN", "LIKELY_BENIGN"),
        ("", "UNCERTAIN_SIGNIFICANCE", "UNCERTAIN_SIGNIFICANCE"),
        ("NOT_PROVIDED", "CAUSATIVE", None),
        (None, "", None),
    ],
)
async def test_only_acmg_classes_count_as_a_classification(
    backend: respx.MockRouter, acmg: str | None, status: str, expected: str | None
) -> None:
    interpretation = {
        "interpretationStatus": status,
        "variantInterpretation": {
            "acmgPathogenicityClassification": acmg,
            "variationDescriptor": {"id": "v1"},
        },
    }
    row = record(
        "pp-1",
        interpretations=[
            {"id": "i", "diagnosis": {"genomicInterpretations": [interpretation]}}
        ],
    )
    backend.get(f"{BASE}/phenopackets/pp-1").mock(
        return_value=httpx.Response(200, json=row)
    )
    client = ApiClient(base_url=BASE)
    result = await get_individual(client, "pp-1", response_mode="full")
    await client.aclose()
    assert result["variants"][0]["classification"] == expected
