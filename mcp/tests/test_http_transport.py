"""End-to-end behaviour of the HTTP transport, over real MCP messages."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

import hnf1b_mcp.server as server
from hnf1b_mcp.config import Settings
from hnf1b_mcp.server import build_app, build_http_app
from hnf1b_mcp.services.capabilities import TOOL_NAMES

from .backend_shapes import record

BACKEND = "http://api.test/api/v2"
_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


@asynccontextmanager
async def _serve(
    peer: str = "203.0.113.9", **settings: Any
) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an HTTP client whose TCP address, as the server sees it, is *peer*."""
    app = build_http_app(Settings(api_base_url=BACKEND, **settings))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=(peer, 40000))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://mcp.test", headers=_HEADERS
        ) as client:
            yield client


async def _call(
    http: httpx.AsyncClient,
    tool: str = "hnf1b_get_individual",
    arguments: dict[str, Any] | None = None,
    path: str = "/",
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = await http.post(
        path,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": tool,
                "arguments": arguments or {"phenopacket_id": "pp-1"},
            },
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


@pytest.fixture
def backend() -> Any:
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BACKEND}/phenopackets/pp-1").mock(
            return_value=httpx.Response(200, json=record("pp-1"))
        )
        router.get(f"{BACKEND}/phenopackets/missing").mock(
            return_value=httpx.Response(404)
        )
        yield router


# ---------------------------------------------------------------------------
# isError
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments", "code"),
    [
        ("hnf1b_get_individual", {"phenopacket_id": "missing"}, "not_found"),
        ("hnf1b_search_variants", {"classification": "bogus"}, "invalid_input"),
        ("hnf1b_search_variants", {"variant_type": "DEL"}, "invalid_input"),
    ],
)
async def test_errors_set_the_protocol_flag_and_keep_the_body(
    backend: respx.MockRouter, tool: str, arguments: dict[str, Any], code: str
) -> None:
    async with _serve() as http:
        result = await _call(http, tool, arguments)
    assert result["isError"] is True
    # Where clients already read it: as structured content and as JSON text.
    assert result["structuredContent"]["is_error"] is True
    assert result["structuredContent"]["error"]["code"] == code
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


async def test_success_is_not_flagged(backend: respx.MockRouter) -> None:
    async with _serve() as http:
        result = await _call(http)
    assert result.get("isError", False) is False
    assert result["structuredContent"]["phenopacket_id"] == "pp-1"


async def test_python_client_raises_on_a_tool_error(backend: respx.MockRouter) -> None:
    async with Client(build_app(Settings(api_base_url=BACKEND))) as client:
        with pytest.raises(ToolError, match="not_found"):
            await client.call_tool(
                "hnf1b_get_individual", {"phenopacket_id": "missing"}
            )


# ---------------------------------------------------------------------------
# Client address: forwarding and rate limits
# ---------------------------------------------------------------------------


def _forwarded(backend: respx.MockRouter) -> str | None:
    value: str | None = backend.calls.last.request.headers.get("X-Real-IP")
    return value


@pytest.mark.parametrize("header", ["X-Forwarded-For", "X-Real-IP"])
async def test_untrusted_peer_cannot_state_an_address(
    backend: respx.MockRouter, header: str
) -> None:
    async with _serve(trusted_proxies=["10.0.0.0/8"]) as http:
        await _call(http, headers={header: "198.51.100.1"})
    assert _forwarded(backend) is None


async def test_no_proxy_is_trusted_by_default(backend: respx.MockRouter) -> None:
    async with _serve(peer="10.0.0.2") as http:
        await _call(http, headers={"X-Forwarded-For": "198.51.100.1"})
    assert _forwarded(backend) is None


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"X-Forwarded-For": "198.51.100.1"}, "198.51.100.1"),
        ({"X-Real-IP": "198.51.100.1"}, "198.51.100.1"),
        # The caller prepended an address; the proxy appended the real one.
        ({"X-Forwarded-For": "192.0.2.66, 198.51.100.1"}, "198.51.100.1"),
        # Two of our own proxies in a row.
        ({"X-Forwarded-For": "192.0.2.66, 198.51.100.1, 10.0.0.3"}, "198.51.100.1"),
        ({"X-Forwarded-For": "garbage"}, None),
        ({}, None),
    ],
)
async def test_trusted_proxy_states_the_client_address(
    backend: respx.MockRouter, headers: dict[str, str], expected: str | None
) -> None:
    async with _serve(peer="10.0.0.2", trusted_proxies=["10.0.0.0/8"]) as http:
        await _call(http, headers=headers)
    assert _forwarded(backend) == expected


async def test_clients_behind_the_proxy_have_separate_limits(
    backend: respx.MockRouter,
) -> None:
    async with _serve(
        peer="10.0.0.2", trusted_proxies=["10.0.0.0/8"], rate_limit_client_rps=0.5
    ) as http:
        busy = {"X-Forwarded-For": "198.51.100.1"}
        results = [await _call(http, headers=busy) for _ in range(4)]
        other = await _call(http, headers={"X-Forwarded-For": "198.51.100.2"})
    assert [r.get("isError", False) for r in results] == [False, False, True, True]
    error = results[-1]["structuredContent"]["error"]
    assert (error["code"], error["limit"]) == ("temporarily_unavailable", "client")
    assert other.get("isError", False) is False


async def test_changing_a_spoofed_header_does_not_reset_the_limit(
    backend: respx.MockRouter,
) -> None:
    async with _serve(rate_limit_client_rps=0.5) as http:
        results = [
            await _call(http, headers={"X-Forwarded-For": f"198.51.100.{i}"})
            for i in range(4)
        ]
    assert [r.get("isError", False) for r in results] == [False, False, True, True]


# ---------------------------------------------------------------------------
# Auth, endpoint, start and stop
# ---------------------------------------------------------------------------


async def test_non_ascii_bearer_token_is_unauthorized_not_a_crash() -> None:
    async with _serve(api_key="secret") as http:
        for token in (b"Bearer s\xe9cret", "Bearer sécret".encode()):
            response = await http.post("/", headers={b"Authorization": token})
            assert response.status_code == 401


async def test_non_ascii_api_key_works() -> None:
    async with _serve(api_key="sécret") as http:
        response = await http.post(
            "/", headers={b"Authorization": "Bearer sécret".encode()}
        )
    assert response.status_code != 401


@pytest.mark.parametrize("path", ["/", "/mcp"])
async def test_endpoint_is_served_at_both_published_addresses(
    backend: respx.MockRouter, path: str
) -> None:
    async with _serve() as http:
        result = await _call(http, path=path)
    assert result["structuredContent"]["phenopacket_id"] == "pp-1"


async def test_mcp_alias_does_not_bypass_authentication() -> None:
    async with _serve(api_key="secret") as http:
        assert (await http.post("/mcp")).status_code == 401


async def test_connections_are_closed_on_shutdown(
    backend: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    clients: list[Any] = []
    original = server.ApiClient

    def capture(*args: Any, **kwargs: Any) -> Any:
        clients.append(original(*args, **kwargs))
        return clients[-1]

    monkeypatch.setattr(server, "ApiClient", capture)
    async with _serve() as http:
        await _call(http)
        assert clients[0]._client.is_closed is False
    assert clients[0]._client.is_closed is True


def test_main_does_not_let_uvicorn_rewrite_the_peer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _App:
        def run(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(server, "build_app", lambda settings: _App())
    server.main()
    assert captured["uvicorn_config"] == {"proxy_headers": False}
    assert captured["path"] == "/"
    assert captured["stateless_http"] is True


async def test_rate_limited_tool_names_are_the_registered_ones() -> None:
    assert {t.name for t in await build_app().list_tools()} == TOOL_NAMES
