"""Rate limiting middleware using Redis for distributed rate limiting.

Implements sliding window rate limiting to prevent API abuse.
Uses Redis for distributed rate limiting across multiple backend instances.
Falls back to in-memory rate limiting if Redis is unavailable.

Configuration is loaded from config.yaml via app.core.config.
"""

import logging
from ipaddress import IPv4Address, IPv6Address, ip_address

from fastapi import HTTPException, Request

from app.core.cache import cache
from app.core.config import parse_networks, settings
from app.utils.audit_logger import log_rate_limit_exceeded

logger = logging.getLogger(__name__)


def _parse_ip(value: str) -> IPv4Address | IPv6Address | None:
    """Parse an address, unwrapping IPv4-mapped IPv6; ``None`` if invalid."""
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def _is_trusted_proxy(host: str) -> bool:
    """Tell whether a peer may speak for somebody else's address."""
    address = _parse_ip(host)
    return address is not None and any(
        address in network for network in parse_networks(settings.TRUSTED_PROXY_IPS)
    )


def get_client_ip(request: Request) -> str:
    """Extract client IP address from request.

    The X-Real-IP and X-Forwarded-For headers are used only when the immediate
    peer is one of ``settings.TRUSTED_PROXY_IPS``. Everybody else could put
    any address there and so choose their own rate-limit bucket.

    Args:
        request: FastAPI request object

    Returns:
        Client IP address as string
    """
    peer = request.client.host if request.client else None
    if peer is None:
        return "unknown"
    if not _is_trusted_proxy(peer):
        return peer

    # X-Forwarded-For can contain multiple IPs; only the last one was appended
    # by the trusted proxy itself.
    forwarded = (
        request.headers.get("X-Real-IP", ""),
        request.headers.get("X-Forwarded-For", "").split(",")[-1],
    )
    for value in forwarded:
        address = _parse_ip(value)
        if address is not None:
            return str(address)
    return peer


async def check_rate_limit(request: Request) -> None:
    """Check if client has exceeded rate limit using Redis.

    Uses sliding window rate limiting with atomic Redis operations.
    Falls back to in-memory rate limiting if Redis is unavailable.

    Args:
        request: FastAPI request object

    Raises:
        HTTPException: 429 Too Many Requests if rate limit exceeded

    Configuration:
        Loaded from config.yaml:
        - rate_limiting.api.requests_per_second: Max requests per window
        - rate_limiting.api.window_seconds: Time window in seconds
    """
    client_ip = get_client_ip(request)
    key = f"rate_limit:{client_ip}"

    # Get rate limit configuration from YAML config
    limit = settings.rate_limiting.api.requests_per_second
    window = settings.rate_limiting.api.window_seconds

    # Increment counter atomically (Redis INCR is atomic)
    count = await cache.incr(key, ttl=window)

    if count > limit:
        log_rate_limit_exceeded(
            client_ip=client_ip,
            request_count=count,
            request_path=request.url.path,
        )
        raise HTTPException(
            status_code=429,
            detail={
                "error": "Rate limit exceeded",
                "message": f"Maximum {limit} requests per {window} seconds allowed",
                "retry_after": window,
                "current_count": count,
            },
            headers={"Retry-After": str(window)},
        )

    logger.debug(
        f"Rate limit check passed for IP {client_ip}: "
        f"{count}/{limit} requests in {window}s"
    )


async def reset_rate_limits() -> None:
    """Reset all rate limit counters.

    Clears all rate limit keys from Redis.
    Useful for testing or administrative purposes.
    """
    deleted = await cache.clear_pattern("rate_limit:*")
    logger.info(f"Reset {deleted} rate limit counters")
