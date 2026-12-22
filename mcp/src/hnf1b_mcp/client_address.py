"""Work out which end client a request comes from, trusting only known proxies.

Behind a reverse proxy every connection has the proxy's address, so the client's
address has to be read from a header. Headers are plain text that any caller can
send, so they are only believed when the connection itself comes from a
configured trusted proxy (``HNF1B_MCP_TRUSTED_PROXIES``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

Networks = Sequence[IPv4Network | IPv6Network]


@dataclass(frozen=True)
class ClientAddress:
    """The address a request is attributed to.

    Attributes:
        address: Textual IP address of the end client, or of the direct peer.
        from_trusted_proxy: Whether a trusted proxy vouched for *address*. Only
            then may it be passed on to the backend.
    """

    address: str
    from_trusted_proxy: bool


_current: ContextVar[ClientAddress | None] = ContextVar(
    "hnf1b_mcp_client_address", default=None
)


def _parse(value: str | None) -> IPv4Address | IPv6Address | None:
    if not value:
        return None
    try:
        parsed = ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _is_trusted(address: IPv4Address | IPv6Address, trusted: Networks) -> bool:
    return any(address in network for network in trusted)


def resolve_client_address(
    peer: str | None, headers: Headers, trusted: Networks
) -> ClientAddress | None:
    """Return the address to attribute a request to.

    Args:
        peer: Address of the direct TCP peer, as seen by the server.
        headers: Request headers.
        trusted: Networks whose members may state the client's address.

    Returns:
        The client's address. For an untrusted peer this is always the peer
        itself, whatever its headers claim. ``None`` when there is no peer (e.g.
        an in-process transport).
    """
    peer_ip = _parse(peer)
    if peer_ip is None:
        return ClientAddress(peer, False) if peer else None
    if not _is_trusted(peer_ip, trusted):
        return ClientAddress(str(peer_ip), False)
    # Every proxy appends the address it saw, so read from the right and stop at
    # the first hop that is not ours: anything further left came from the client.
    client: IPv4Address | IPv6Address | None = None
    for hop in reversed(headers.get("x-forwarded-for", "").split(",")):
        parsed = _parse(hop)
        if parsed is None:
            break
        client = parsed
        if not _is_trusted(parsed, trusted):
            break
    if client is None:
        client = _parse(headers.get("x-real-ip"))
    if client is None:
        return ClientAddress(str(peer_ip), False)
    return ClientAddress(str(client), True)


def forwarded_client_address() -> str | None:
    """Return the current client's address if a trusted proxy vouched for it."""
    current = _current.get()
    return current.address if current and current.from_trusted_proxy else None


def rate_limit_key() -> str:
    """Return the key the current request's rate limits are counted under.

    IPv6 clients are grouped by /64, the block a single subscriber controls.
    """
    current = _current.get()
    if current is None:
        return "local"
    parsed = _parse(current.address)
    if isinstance(parsed, IPv6Address):
        return str(ip_network((parsed, 64), strict=False))
    return current.address


class ClientAddressMiddleware:
    """ASGI middleware that records the client address for the current request."""

    def __init__(self, app: ASGIApp, trusted_proxies: Networks = ()) -> None:
        """Wrap *app*.

        Args:
            app: The wrapped ASGI application.
            trusted_proxies: Networks whose members may state the client address.
        """
        self._app = app
        self._trusted = tuple(trusted_proxies)
        self._warned = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Resolve and publish the client address, then call the wrapped app."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        peer = scope.get("client")
        resolved = resolve_client_address(
            peer[0] if peer else None, headers, self._trusted
        )
        if (
            not self._warned
            and "x-forwarded-for" in headers
            and resolved is not None
            and not resolved.from_trusted_proxy
        ):
            self._warned = True
            logger.warning(
                "Ignoring X-Forwarded-For from untrusted peer %s; if that is your"
                " reverse proxy, add it to HNF1B_MCP_TRUSTED_PROXIES, otherwise"
                " all its users share one rate limit",
                resolved.address,
            )
        token = _current.set(resolved)
        try:
            await self._app(scope, receive, send)
        finally:
            _current.reset(token)
