"""Read-only httpx client restricted to the endpoint allowlist, with a TTL cache."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import OrderedDict
from collections.abc import Iterator
from typing import Any

import httpx

from ..client_address import forwarded_client_address
from ..contract import (
    MOLECULAR_CONSEQUENCE_VALUES,
    PROTEIN_DOMAIN_VALUES,
    VARIANT_CLASSIFICATION_VALUES,
    VARIANT_TYPE_VALUES,
)
from ..services.errors import McpToolError
from .allowlist import assert_allowed

MAX_CACHE_ENTRIES: int = 500

#: Default ceiling for the summed size of all cached response bodies.
DEFAULT_CACHE_MAX_BYTES: int = 64 * 1024 * 1024

#: A single body larger than this is served but never cached: a page of a few
#: hundred full phenopackets would push out everything that is worth keeping.
MAX_CACHEABLE_BODY_BYTES: int = 2 * 1024 * 1024

#: The backend joins its validation errors into one string; this reads the first.
_BACKEND_422_DETAIL = re.compile(
    r"(?:query|path|header)\.(?P<field>[^:]+): (?P<message>.+?)"
    r"(?=; (?:query|path|header)\.|$)",
    re.DOTALL,
)

#: Map of upstream query-parameter names → the contract enum that constrains
#: them. Used to surface ``allowed`` values in 422 error envelopes so a calling
#: LLM can self-correct in a single retry.
_FIELD_ALLOWED: dict[str, list[str]] = {
    "classification": sorted(VARIANT_CLASSIFICATION_VALUES),
    "consequence": sorted(MOLECULAR_CONSEQUENCE_VALUES),
    "variant_type": sorted(VARIANT_TYPE_VALUES),
    "domain": sorted(PROTEIN_DOMAIN_VALUES),
}


def _build_422_error(resp: httpx.Response) -> McpToolError:
    """Translate an upstream 422 into an actionable ``invalid_input`` error.

    Parses the backend's ``{"detail": "query.<field>: <message>; ..."}``, or the
    plain FastAPI list (``[{"loc":[...],"msg":"...","input":...}]``), to name
    the offending field and value, attaching ``field``, ``allowed`` (when the field
    maps to a known contract enum), ``hint``, and the raw ``upstream_detail`` so
    a consuming model can correct its call without fetching raw schemas.

    Args:
        resp: The 422 :class:`httpx.Response` returned by the upstream API.

    Returns:
        A populated :class:`McpToolError` with code ``invalid_input``.
    """
    try:
        body: Any = resp.json()
    except (json.JSONDecodeError, ValueError):
        body = None

    detail = body.get("detail") if isinstance(body, dict) else None

    errors: Any = detail
    if isinstance(detail, str) and (match := _BACKEND_422_DETAIL.match(detail)):
        errors = [{"loc": [match["field"]], "msg": match["message"]}]

    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        first = errors[0]
        loc = first.get("loc") or []
        field = str(loc[-1]) if loc else "unknown"
        upstream_msg = str(first.get("msg") or "value not permitted by the data API")
        bad_value = first.get("input")
        allowed = _FIELD_ALLOWED.get(field)

        if bad_value is not None:
            message = f"invalid value {bad_value!r} for '{field}': {upstream_msg}"
        else:
            message = f"invalid value for '{field}': {upstream_msg}"

        if allowed is not None:
            hint = f"use one of the allowed values for '{field}'"
        else:
            hint = (
                "check the parameter against hnf1b_get_capabilities filterable_fields"
            )

        return McpToolError(
            "invalid_input",
            message,
            field=field,
            allowed=allowed,
            hint=hint,
            upstream_detail=detail,
        )

    # Unparseable / non-standard body: still surface *something* actionable.
    return McpToolError(
        "invalid_input",
        "the data API rejected the request parameters",
        field="unknown",
        hint="check parameters against hnf1b_get_capabilities filterable_fields",
        upstream_detail=detail if detail is not None else body,
    )


class _ResponseCache:
    """TTL + LRU cache of raw response bodies, bounded by bytes and by count.

    Bodies are kept as the bytes that came over the wire, not as parsed JSON:
    their length is then their real cost (parsed JSON takes several times more),
    and every caller parses its own copy, so nobody can alter a cached answer.
    """

    def __init__(self, ttl: float, max_bytes: int) -> None:
        """Create an empty cache.

        Args:
            ttl: Lifetime of an entry in seconds.
            max_bytes: Ceiling for the summed body size of all entries.
        """
        self._ttl = ttl
        self._max_bytes = max_bytes
        self._entries: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self.total_bytes = 0

    def __len__(self) -> int:
        """Return the number of stored entries."""
        return len(self._entries)

    def __iter__(self) -> Iterator[str]:
        """Iterate over the stored keys, least recently used first."""
        return iter(self._entries)

    def _drop(self, key: str) -> None:
        self.total_bytes -= len(self._entries.pop(key)[1])

    def get(self, key: str) -> bytes | None:
        """Return the live body for *key*, or ``None``."""
        hit = self._entries.get(key)
        if hit is None:
            return None
        if hit[0] <= time.monotonic():
            self._drop(key)
            return None
        self._entries.move_to_end(key)
        return hit[1]

    def put(self, key: str, body: bytes) -> None:
        """Store *body*, purging expired entries and evicting down to the bounds."""
        now = time.monotonic()
        for stale in [k for k, (expiry, _) in self._entries.items() if expiry <= now]:
            self._drop(stale)
        if key in self._entries:
            self._drop(key)
        if self._ttl <= 0 or len(body) > min(MAX_CACHEABLE_BODY_BYTES, self._max_bytes):
            return
        self._entries[key] = (now + self._ttl, body)
        self.total_bytes += len(body)
        while (
            self.total_bytes > self._max_bytes or len(self._entries) > MAX_CACHE_ENTRIES
        ):
            self._drop(next(iter(self._entries)))


class ApiClient:
    """Async client for the public /api/v2 surface (allowlisted GETs only)."""

    def __init__(
        self,
        base_url: str,
        timeout: float = 30.0,
        cache_ttl: int = 300,
        cache_max_bytes: int = DEFAULT_CACHE_MAX_BYTES,
    ) -> None:
        """Initialize the client with a base URL, request timeout, and cache TTL.

        Args:
            base_url: Base URL for the API (e.g. ``http://host/api/v2``).
            timeout: HTTP request timeout in seconds.
            cache_ttl: Time-to-live for cached responses in seconds.
            cache_max_bytes: Ceiling for the summed size of cached bodies.
        """
        self._base_url = base_url
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._cache = _ResponseCache(cache_ttl, cache_max_bytes)
        self._inflight: dict[str, asyncio.Task[bytes]] = {}

    def _http(self) -> httpx.AsyncClient:
        """Return the open HTTP client, creating it on first use or after close."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                headers={"Accept": "application/json"},
            )
        return self._client

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET an allowlisted path and return the parsed JSON body.

        Identical requests that are already on their way share one upstream
        call.

        Args:
            path: The API path relative to ``base_url`` (must be allowlisted).
            params: Optional query parameters forwarded to the request.

        Returns:
            The deserialized JSON response body, owned by the caller.

        Raises:
            PermissionError: If *path* is not on the allowlist.
            McpToolError: On 404 (``not_found``), 422 (``invalid_input``),
                5xx (``temporarily_unavailable``), or network errors.
        """
        assert_allowed(path)
        key = path + "?" + json.dumps(params or {}, sort_keys=True)
        body = self._cache.get(key)
        if body is None:
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.create_task(self._fetch(key, path, params))
                self._inflight[key] = task
                task.add_done_callback(lambda done: self._forget(key, done))
            # shield: one caller giving up must not cancel the others' request.
            body = await asyncio.shield(task)
        try:
            return json.loads(body)
        except ValueError as e:
            raise McpToolError(
                "temporarily_unavailable", "upstream API returned an unreadable body"
            ) from e

    def _forget(self, key: str, task: asyncio.Task[bytes]) -> None:
        """Drop a finished request and mark its exception as seen."""
        self._inflight.pop(key, None)
        if not task.cancelled():
            task.exception()

    async def _fetch(self, key: str, path: str, params: dict[str, Any] | None) -> bytes:
        """Request *path* upstream, map failures, cache and return the raw body."""
        # The backend rate-limits per address; without this every MCP user
        # would share the budget of the MCP container's own address.
        address = forwarded_client_address()
        headers = {"X-Real-IP": address} if address else None
        try:
            resp = await self._http().get(path, params=params, headers=headers)
        except httpx.TimeoutException as e:
            raise McpToolError(
                "temporarily_unavailable", "upstream API timed out"
            ) from e
        except httpx.HTTPError as e:
            raise McpToolError("temporarily_unavailable", "upstream API error") from e
        if resp.status_code == 404:
            # Domain-framed message only — never echo the internal API route
            # (path leakage). Callers that can name the resource (e.g.
            # get_variant) raise their own more specific not_found upstream.
            raise McpToolError(
                "not_found",
                "the requested record was not found",
                hint=(
                    "verify the identifier via hnf1b_search or"
                    " hnf1b_resolve_terms before fetching"
                ),
            )
        if resp.status_code == 422:
            raise _build_422_error(resp)
        if resp.status_code >= 500:
            raise McpToolError("temporarily_unavailable", "upstream API unavailable")
        if resp.status_code == 429:
            raise McpToolError(
                "temporarily_unavailable",
                "the data API is rate-limiting this client",
                hint="wait a few seconds, then retry the same call",
            )
        # Map any remaining 4xx (400/401/403/405/409/…) into the clean
        # envelope so a rejected request (e.g. a bad sort/filter value that the
        # backend 400s on) never escapes as an uncaught httpx.HTTPStatusError.
        # 400/409 = caller-correctable (invalid_input); other 4xx are treated as
        # transiently unavailable for this read-only public surface.
        if 400 <= resp.status_code < 500:
            if resp.status_code in (400, 409):
                raise McpToolError(
                    "invalid_input",
                    "the data API rejected the request parameters",
                    hint=(
                        "check the parameter values against"
                        " hnf1b_get_capabilities filterable_fields"
                    ),
                )
            raise McpToolError(
                "temporarily_unavailable",
                "the data API rejected the request",
            )
        if not resp.is_success:  # e.g. an unexpected redirect
            raise McpToolError(
                "temporarily_unavailable", "unexpected answer from the data API"
            )
        body = resp.content
        self._cache.put(key, body)
        return body

    async def aclose(self) -> None:
        """Close the underlying HTTP client (a later ``get`` reopens it)."""
        if self._client is not None:
            await self._client.aclose()
