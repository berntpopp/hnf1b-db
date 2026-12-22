"""Per-endpoint rate limiting via FastAPI Depends().

Uses cache.incr() with TTL for counting: a fixed window that starts with the
first request, in Redis and in the in-memory fallback alike.
"""

from fastapi import HTTPException, Request, status

from app.core.cache import cache
from app.middleware.rate_limiter import get_client_ip
from app.utils.audit_logger import log_rate_limit_exceeded


class RateLimiter:
    """FastAPI dependency for per-endpoint rate limiting.

    Usage:
        @router.post("/reset", dependencies=[Depends(RateLimiter("reset", 3, 3600))])
        async def request_reset(...): ...
    """

    def __init__(self, key_prefix: str, max_requests: int, window_seconds: int):
        """Initialize rate limiter.

        Args:
            key_prefix: Unique prefix for the cache key (e.g., "reset", "login").
            max_requests: Maximum number of requests allowed per window.
            window_seconds: Time window in seconds for the rate limit.
        """
        self.key_prefix = key_prefix
        self.max_requests = max_requests
        self.window_seconds = window_seconds

    async def __call__(self, request: Request) -> None:
        """Check the per-IP rate limit; raise 429 if exceeded."""
        await self.check(request, get_client_ip(request))

    async def check(self, request: Request, subject: str) -> None:
        """Count one request for ``subject``; raise 429 if over the limit.

        Args:
            request: Current request, for the audit log
            subject: Who is being limited, e.g. an IP address or a user
        """
        key = f"rate:{self.key_prefix}:{subject}"
        count = await cache.incr(key, ttl=self.window_seconds)

        if count > self.max_requests:
            log_rate_limit_exceeded(
                client_ip=get_client_ip(request),
                request_count=count,
                # Not the URL path: some of these carry a credential token.
                request_path=self.key_prefix,
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded. "
                    f"Max {self.max_requests} requests per {self.window_seconds}s."
                ),
                headers={"Retry-After": str(self.window_seconds)},
            )
