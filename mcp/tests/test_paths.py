"""Path building and the allowlist against values that try to change the route."""

from __future__ import annotations

import httpx
import pytest
import respx

from hnf1b_mcp.client.allowlist import is_allowed
from hnf1b_mcp.client.api_client import ApiClient
from hnf1b_mcp.client.paths import build_path
from hnf1b_mcp.contract._generated_paths import (
    PHENOPACKETS_BY_PHENOPACKET_ID,
    PHENOPACKETS_BY_VARIANT_BY_VARIANT_ID,
)
from hnf1b_mcp.services.errors import McpToolError
from hnf1b_mcp.services.individuals import get_individual

from .backend_shapes import record

BASE = "http://api.test/api/v2"

#: Decoded by the server, each of these names a different route than the
#: allowlist rule for ``/phenopackets/{id}`` meant to open.
_ROUTE_CHANGERS = ["", "  ", ".", "..", "a/b", "x/history", "a\\b", "a\nb"]


@pytest.mark.parametrize("value", _ROUTE_CHANGERS)
def test_value_that_is_not_one_segment_is_refused(value: str) -> None:
    with pytest.raises(McpToolError) as exc:
        build_path(PHENOPACKETS_BY_PHENOPACKET_ID, phenopacket_id=value)
    assert exc.value.code == "invalid_input"
    assert exc.value.details["field"] == "phenopacket_id"


def test_special_characters_are_encoded_not_interpreted() -> None:
    path = build_path(
        PHENOPACKETS_BY_VARIANT_BY_VARIANT_ID, variant_id="HNF1B:c.494G>A?x=1#%2F"
    )
    assert path == "/phenopackets/by-variant/HNF1B%3Ac.494G%3EA%3Fx%3D1%23%252F"
    assert is_allowed(path)


@pytest.mark.parametrize(
    "path",
    [
        "/phenopackets/a%2Fhistory",
        "/phenopackets/a%2fhistory",
        "/phenopackets/..",
        "/phenopackets/%2e%2e",
        "/phenopackets/batch?phenopacket_ids=a",
        "/phenopackets/a#b",
        "/publications/123%2Fmetadata",
        "/%61dmin/sync",
    ],
)
def test_allowlist_judges_the_path_the_server_will_route(path: str) -> None:
    assert not is_allowed(path)


@respx.mock
async def test_crafted_id_never_reaches_the_backend() -> None:
    route = respx.route(host="api.test").mock(return_value=httpx.Response(200, json={}))
    client = ApiClient(base_url=BASE)
    for value in ("x%2Fhistory", "batch?phenopacket_ids=a"):
        with pytest.raises(McpToolError):
            await get_individual(client, value)
    await client.aclose()
    # Sent as an opaque id, i.e. encoded once more, never as another route.
    for call in route.calls:
        assert call.request.url.raw_path.startswith(b"/api/v2/phenopackets/")
        assert b"?" not in call.request.url.raw_path
        assert b"%252F" in call.request.url.raw_path or b"%3F" in (
            call.request.url.raw_path
        )


@respx.mock
async def test_answer_without_an_id_is_an_error_not_an_empty_record() -> None:
    respx.get(f"{BASE}/phenopackets/X").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    client = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc:
        await get_individual(client, "X")
    await client.aclose()
    assert exc.value.code == "temporarily_unavailable"


@respx.mock
async def test_ordinary_id_still_works() -> None:
    respx.get(f"{BASE}/phenopackets/pp-1").mock(
        return_value=httpx.Response(200, json=record("pp-1"))
    )
    client = ApiClient(base_url=BASE)
    assert (await get_individual(client, " pp-1 "))["phenopacket_id"] == "pp-1"
    await client.aclose()
