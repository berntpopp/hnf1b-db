"""Tests for hnf1b_mcp.services.search."""

from __future__ import annotations

import pytest
import respx

from hnf1b_mcp.client.api_client import ApiClient
from hnf1b_mcp.services.errors import McpToolError
from hnf1b_mcp.services.search import search

from .backend_shapes import global_search

BASE = "http://api.test/api/v2"

# ---------------------------------------------------------------------------
# Fixture data — a mix of pp_, var_, pub_, gene_ prefixed IDs
# ---------------------------------------------------------------------------

_SEARCH_RESPONSE = {
    "results": [
        {
            "id": "pp_001",
            "label": "Individual 001",
            "type": "individual",
            "subtype": "phenopacket",
            "extra_info": None,
            "score": 0.95,
        },
        {
            "id": "var_HNF1B:c.494G>A",
            "label": "c.494G>A (p.Arg165Gln)",
            "type": "variant",
            "subtype": "SNV",
            "extra_info": "PATHOGENIC",
            "score": 0.88,
        },
        {
            "id": "pub_12345678",
            "label": "Smith et al. 2020",
            "type": "publication",
            "subtype": None,
            "extra_info": None,
            "score": 0.75,
        },
        {
            "id": "gene_HNF1B",
            "label": "HNF1B",
            "type": "gene",
            "subtype": None,
            "extra_info": None,
            "score": 0.70,
        },
    ]
}

_EMPTY_RESPONSE: dict = {"results": []}


# ---------------------------------------------------------------------------
# URI derivation tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_search_uri_individual_prefix():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    individual_hits = [h for h in result["hits"] if h["type"] == "individual"]
    assert len(individual_hits) == 1
    assert individual_hits[0]["uri"] == "hnf1b://individual/001"
    assert individual_hits[0]["id"] == "pp_001"


@pytest.mark.asyncio
@respx.mock
async def test_search_uri_variant_prefix():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    variant_hits = [h for h in result["hits"] if h["type"] == "variant"]
    assert len(variant_hits) == 1
    assert variant_hits[0]["uri"] == "hnf1b://variant/HNF1B:c.494G>A"
    assert variant_hits[0]["id"] == "var_HNF1B:c.494G>A"


@pytest.mark.asyncio
@respx.mock
async def test_search_uri_publication_prefix():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    pub_hits = [h for h in result["hits"] if h["type"] == "publication"]
    assert len(pub_hits) == 1
    assert pub_hits[0]["uri"] == "hnf1b://publication/PMID:12345678"
    assert pub_hits[0]["id"] == "pub_12345678"


@pytest.mark.asyncio
@respx.mock
async def test_search_uri_gene_prefix():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B", types=("gene",))
    await c.aclose()

    gene_hits = [h for h in result["hits"] if h["type"] == "gene"]
    assert len(gene_hits) == 1
    assert gene_hits[0]["uri"] == "hnf1b://gene/HNF1B"
    assert gene_hits[0]["id"] == "gene_HNF1B"


# ---------------------------------------------------------------------------
# Type filtering tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_search_filter_variant_only():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B", types=("variant",))
    await c.aclose()

    assert len(result["hits"]) == 1
    assert result["hits"][0]["type"] == "variant"
    # counts should only include requested types
    assert "variant" in result["counts"]
    assert result["counts"]["variant"] == 1


@pytest.mark.asyncio
@respx.mock
async def test_search_filter_individual_and_publication():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B", types=("individual", "publication"))
    await c.aclose()

    types_in_hits = {h["type"] for h in result["hits"]}
    assert types_in_hits == {"individual", "publication"}
    assert result["counts"]["individual"] == 1
    assert result["counts"]["publication"] == 1


@pytest.mark.asyncio
@respx.mock
async def test_search_default_types_excludes_gene():
    """Default types=(individual, variant, publication) excludes gene hits."""
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    types_in_hits = {h["type"] for h in result["hits"]}
    assert "gene" not in types_in_hits
    assert "gene" not in result["counts"]


# ---------------------------------------------------------------------------
# Counts and structure tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_search_counts_per_type():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(
        c,
        query="HNF1B",
        types=("individual", "variant", "publication", "gene"),
    )
    await c.aclose()

    assert result["counts"]["individual"] == 1
    assert result["counts"]["variant"] == 1
    assert result["counts"]["publication"] == 1
    assert result["counts"]["gene"] == 1


@pytest.mark.asyncio
@respx.mock
async def test_search_result_structure():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    assert "query" in result
    assert result["query"] == "HNF1B"
    assert "hits" in result
    assert "counts" in result
    assert "guidance" in result
    assert isinstance(result["hits"], list)
    assert isinstance(result["counts"], dict)
    assert isinstance(result["guidance"], str)


@pytest.mark.asyncio
@respx.mock
async def test_search_hit_fields():
    """Each hit contains type, id, label, uri."""
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    for hit in result["hits"]:
        assert "type" in hit
        assert "id" in hit
        assert "label" in hit
        assert "uri" in hit


# ---------------------------------------------------------------------------
# Empty results test
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_search_empty_results():
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_EMPTY_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="nonexistent_xyz_query_123")
    await c.aclose()

    assert result["hits"] == []
    assert result["counts"] == {}
    assert result["query"] == "nonexistent_xyz_query_123"


# ---------------------------------------------------------------------------
# Query param forwarding tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_search_passes_query_and_page_size():
    route = respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_EMPTY_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    await search(c, query="kidney", limit=15)
    await c.aclose()

    call = route.calls[0]
    params = dict(call.request.url.params)
    assert params["q"] == "kidney"
    assert params["page_size"] == "15"


@pytest.mark.asyncio
@respx.mock
async def test_search_single_type_passes_type_param():
    """When types has a single entry, the type param is sent to the backend."""
    route = respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_EMPTY_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    await search(c, query="HNF1B", types=("variant",))
    await c.aclose()

    call = route.calls[0]
    params = dict(call.request.url.params)
    assert "type" in params


# ---------------------------------------------------------------------------
# Input validation tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_empty_query_raises():
    c = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc_info:
        await search(c, query="")
    await c.aclose()

    assert exc_info.value.code == "invalid_input"
    assert exc_info.value.details.get("argument") == "query"


@pytest.mark.asyncio
async def test_search_blank_query_raises():
    c = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc_info:
        await search(c, query="   ")
    await c.aclose()

    assert exc_info.value.code == "invalid_input"


@pytest.mark.asyncio
async def test_search_invalid_type_raises():
    c = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc_info:
        await search(c, query="HNF1B", types=("bogus_type",))
    await c.aclose()

    assert exc_info.value.code == "invalid_input"
    assert exc_info.value.details.get("argument") == "types"


@pytest.mark.asyncio
async def test_search_invalid_limit_raises():
    c = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc_info:
        await search(c, query="HNF1B", limit=0)
    await c.aclose()

    assert exc_info.value.code == "invalid_input"
    assert exc_info.value.details.get("argument") == "limit"


def test_pub_uri_not_double_prefixed():
    from hnf1b_mcp.services.search import _derive_uri

    # id already carrying PMID: must not become PMID:PMID:
    norm_type, uri, resolve_with = _derive_uri("pub_PMID:30666461")
    assert (norm_type, uri) == ("publication", "hnf1b://publication/PMID:30666461")
    assert resolve_with == {
        "tool": "hnf1b_get_publications",
        "argument": "citing_pmid",
        "value": "30666461",
    }
    # bare numeric id still gets a single PMID: prefix
    norm_type2, uri2, _ = _derive_uri("pub_30666461")
    assert (norm_type2, uri2) == ("publication", "hnf1b://publication/PMID:30666461")


def test_single_type_token_is_backend_capitalized():
    """Single-type search must send the MV's capitalized token, not lowercase."""
    from hnf1b_mcp.services.search import _TYPE_TOKEN

    assert _TYPE_TOKEN["individual"] == "Phenopacket"
    assert _TYPE_TOKEN["variant"] == "Variant"
    assert _TYPE_TOKEN["publication"] == "Publication"
    assert _TYPE_TOKEN["gene"] == "Gene"


@pytest.mark.asyncio
@respx.mock
async def test_search_hits_carry_resolve_with():
    """Each typed hit carries an explicit tool+argument handoff descriptor."""
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(
        c, query="HNF1B", types=("individual", "variant", "publication", "gene")
    )
    await c.aclose()

    by_type = {h["type"]: h for h in result["hits"]}
    assert by_type["individual"]["resolve_with"]["tool"] == "hnf1b_get_individual"
    assert by_type["individual"]["resolve_with"]["value"] == "001"
    assert by_type["variant"]["resolve_with"]["tool"] == "hnf1b_get_variant"
    assert by_type["variant"]["resolve_with"]["value"] == "HNF1B:c.494G>A"
    assert by_type["gene"]["resolve_with"]["tool"] == "hnf1b_get_gene_context"


_PUB_ONLY_RESPONSE = {
    "results": [
        {"id": "pub_12345678", "label": "Smith et al. 2020", "type": "publication"},
        {"id": "pub_22222222", "label": "Doe et al. 2021", "type": "publication"},
    ]
}


@pytest.mark.asyncio
@respx.mock
async def test_search_publication_only_emits_phenotype_hint():
    """A phenotype-ish query matching only publications nudges to the HPO path."""
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_PUB_ONLY_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    # Default types include individual + variant, but only publications matched.
    result = await search(c, query="renal cysts and diabetes")
    await c.aclose()

    assert set(result["counts"]) == {"publication"}
    assert "phenotype_hint" in result
    assert "hnf1b_resolve_terms" in result["phenotype_hint"]
    assert "hnf1b_find_individuals_by_phenotype" in result["phenotype_hint"]


@pytest.mark.asyncio
@respx.mock
async def test_search_with_individual_hits_omits_phenotype_hint():
    """The nudge is suppressed when individuals/variants are among the hits."""
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B")
    await c.aclose()

    assert "phenotype_hint" not in result


# ---------------------------------------------------------------------------
# Relevance score forwarding — the backend computes a numeric score per hit
# (ts_rank / trigram similarity, 0–1, higher = better). The MCP must forward
# it verbatim so a client can rank strong vs. weak matches.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_search_hit_forwards_backend_score():
    """A hit's backend ``score`` is forwarded verbatim onto the shaped hit."""
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_SEARCH_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(
        c, query="HNF1B", types=("individual", "variant", "publication", "gene")
    )
    await c.aclose()

    by_type = {h["type"]: h for h in result["hits"]}
    assert by_type["individual"]["score"] == 0.95
    assert by_type["variant"]["score"] == 0.88
    assert by_type["publication"]["score"] == 0.75
    assert by_type["gene"]["score"] == 0.70


_NO_SCORE_RESPONSE = {
    "results": [
        {
            "id": "pp_777",
            "label": "Individual 777",
            "type": "individual",
            "subtype": None,
            "extra_info": None,
        }
    ]
}


@pytest.mark.asyncio
@respx.mock
async def test_search_hit_without_score_omits_key():
    """A hit lacking a backend ``score`` shapes cleanly with NO ``score`` key.

    The forward must be guarded so a missing score never crashes and never
    fabricates a value (e.g. a misleading 0).
    """
    respx.get(f"{BASE}/search/global").mock(
        side_effect=global_search(_NO_SCORE_RESPONSE["results"])
    )
    c = ApiClient(base_url=BASE)
    result = await search(c, query="HNF1B", types=("individual",))
    await c.aclose()

    assert len(result["hits"]) == 1
    hit = result["hits"][0]
    assert hit["id"] == "pp_777"
    assert "score" not in hit


# ---------------------------------------------------------------------------
# Several types at once
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_weaker_matching_type_is_not_crowded_out():
    """A page full of publications must not make the individuals disappear."""
    items = [
        {"id": f"pub_{n}", "label": f"Paper {n}", "score": 0.9} for n in range(50)
    ] + [{"id": f"pp_{n}", "label": f"Person {n}", "score": 0.95} for n in range(3)]
    route = respx.get(f"{BASE}/search/global").mock(side_effect=global_search(items))
    c = ApiClient(base_url=BASE)
    result = await search(c, query="renal", types=("individual", "publication"))
    await c.aclose()

    assert {call.request.url.params["type"] for call in route.calls} == {
        "Phenopacket",
        "Publication",
    }
    assert result["counts"] == {"individual": 3, "publication": 7}
    assert result["totals"] == {"individual": 3, "publication": 50}
    assert result["total"] == 53
    assert result["has_more"] is True
    assert "phenotype_hint" not in result


@pytest.mark.asyncio
@respx.mock
async def test_merge_keeps_the_backend_order_within_a_type():
    """Exact matches come first even when a partial match has a higher score."""
    items = [
        {"id": "pp_exact", "label": "exact", "score": 0.1},
        {"id": "pp_partial", "label": "partial", "score": 0.9},
        {"id": "pub_1", "label": "paper", "score": 0.5},
    ]
    respx.get(f"{BASE}/search/global").mock(side_effect=global_search(items))
    c = ApiClient(base_url=BASE)
    result = await search(c, query="x", types=("individual", "publication"))
    await c.aclose()
    assert [h["id"] for h in result["hits"]] == ["pub_1", "pp_exact", "pp_partial"]


@pytest.mark.asyncio
async def test_search_limit_above_the_backend_page_is_refused():
    c = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc_info:
        await search(c, query="HNF1B", limit=101)
    await c.aclose()
    assert exc_info.value.details["argument"] == "limit"
