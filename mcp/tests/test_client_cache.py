"""Memory bounds, isolation and request sharing of the API client."""

from __future__ import annotations

import asyncio

import httpx
import pytest
import respx

import hnf1b_mcp.client.api_client as mod
from hnf1b_mcp.client.api_client import ApiClient
from hnf1b_mcp.services.errors import McpToolError

BASE = "http://api.test/api/v2"


def _mock(pp_id: str, size: int = 100) -> respx.Route:
    return respx.get(f"{BASE}/phenopackets/{pp_id}").mock(
        return_value=httpx.Response(200, json={"id": pp_id, "pad": "x" * size})
    )


@respx.mock
async def test_cache_is_bounded_by_bytes() -> None:
    client = ApiClient(base_url=BASE, cache_max_bytes=5_000)
    for i in range(20):
        _mock(str(i), 1_000)
        await client.get(f"/phenopackets/{i}")
        assert client._cache.total_bytes <= 5_000
    assert 1 <= len(client._cache) <= 4
    await client.aclose()


@respx.mock
async def test_large_body_is_served_but_not_cached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mod, "MAX_CACHEABLE_BODY_BYTES", 1_000)
    client = ApiClient(base_url=BASE)
    route = _mock("big", 5_000)
    assert len((await client.get("/phenopackets/big"))["pad"]) == 5_000
    await client.get("/phenopackets/big")
    assert route.call_count == 2
    assert client._cache.total_bytes == len(client._cache) == 0
    await client.aclose()


@respx.mock
async def test_expired_entries_are_freed_by_the_next_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [0.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    cache = mod._ResponseCache(ttl=10, max_bytes=10_000)
    for i in range(5):
        cache.put(str(i), b"x" * 100)
    now[0] = 11.0
    cache.put("new", b"y")
    assert list(cache) == ["new"]
    assert cache.total_bytes == 1


@respx.mock
async def test_caller_cannot_alter_the_cached_answer() -> None:
    respx.get(f"{BASE}/phenopackets/by-variant/v").mock(
        return_value=httpx.Response(200, json=[{"phenopacket_id": "a"}])
    )
    client = ApiClient(base_url=BASE)
    (await client.get("/phenopackets/by-variant/v")).append("garbage")
    assert await client.get("/phenopackets/by-variant/v") == [{"phenopacket_id": "a"}]
    await client.aclose()


@respx.mock
async def test_identical_concurrent_requests_share_one_upstream_call() -> None:
    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.02)
        return httpx.Response(200, json={"id": "X"})

    route = respx.get(f"{BASE}/phenopackets/X").mock(side_effect=slow)
    client = ApiClient(base_url=BASE)
    first = asyncio.create_task(client.get("/phenopackets/X"))
    others = [asyncio.create_task(client.get("/phenopackets/X")) for _ in range(9)]
    await asyncio.sleep(0)
    first.cancel()  # one caller leaving must not take the others down
    assert await asyncio.gather(*others) == [{"id": "X"}] * 9
    assert route.call_count == 1
    assert not client._inflight
    await client.aclose()


@respx.mock
async def test_shared_failure_reaches_every_caller_and_is_not_kept() -> None:
    route = respx.get(f"{BASE}/phenopackets/X").mock(return_value=httpx.Response(503))
    client = ApiClient(base_url=BASE)
    results = await asyncio.gather(
        *(client.get("/phenopackets/X") for _ in range(3)), return_exceptions=True
    )
    assert all(isinstance(r, McpToolError) for r in results)
    route.mock(return_value=httpx.Response(200, json={"id": "X"}))
    assert await client.get("/phenopackets/X") == {"id": "X"}
    await client.aclose()


@respx.mock
async def test_client_can_be_used_again_after_close() -> None:
    _mock("X")
    client = ApiClient(base_url=BASE, cache_ttl=0)
    await client.get("/phenopackets/X")
    await client.aclose()
    assert (await client.get("/phenopackets/X"))["id"] == "X"
    await client.aclose()


@respx.mock
async def test_backend_rate_limit_is_named_as_such() -> None:
    respx.get(f"{BASE}/phenopackets/X").mock(return_value=httpx.Response(429))
    client = ApiClient(base_url=BASE)
    with pytest.raises(McpToolError) as exc:
        await client.get("/phenopackets/X")
    await client.aclose()
    assert exc.value.code == "temporarily_unavailable"
    assert "rate-limiting" in exc.value.message
