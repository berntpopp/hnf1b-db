"""The one HTTP client for the Ensembl REST API (VEP and Variant Recoder).

It separates "Ensembl rejects this variant" (:class:`VEPNotFoundError`) from
"Ensembl gave no answer" (every other :class:`VEPError`), so that no caller has
to guess, and it owns rate limiting, retries and ``Retry-After`` handling.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Dict, Mapping, Optional

import httpx

from app.core.config import settings
from app.core.retry import RetryConfig
from app.services.rate_limiter import RateLimiter, get_ensembl_limiter

from .errors import (
    VEPAPIError,
    VEPError,
    VEPNotFoundError,
    VEPRateLimitError,
    VEPTimeoutError,
)

logger = logging.getLogger(__name__)

#: Longest single wait while a person waits for the response, in seconds.
INTERACTIVE_MAX_WAIT = 5.0
#: Longest single wait of a background sync, in seconds.
BACKGROUND_MAX_WAIT = 60.0

_DEFAULT_RETRY_AFTER = 60.0
_TRANSIENT_STATUS = frozenset({500, 502, 503, 504})

#: Plugins and annotations that every stored or served VEP result contains.
VEP_PARAMS: Mapping[str, str] = {
    "CADD": "1",
    "hgvs": "1",
    "mane": "1",
    "gencode_primary": "1",
}


def parse_retry_after(headers: Mapping[str, str]) -> float:
    """Return the seconds of a ``Retry-After`` header.

    Ensembl sends a float such as ``40.0``. A missing or unreadable value
    counts as one minute.
    """
    try:
        seconds = float(headers.get("Retry-After", _DEFAULT_RETRY_AFTER))
    except (TypeError, ValueError):
        return _DEFAULT_RETRY_AFTER
    if not math.isfinite(seconds):
        return _DEFAULT_RETRY_AFTER
    return max(seconds, 0.0)


def warn_if_quota_is_low(headers: Mapping[str, str]) -> Optional[str]:
    """Log and return a warning when under 10 % of the hourly quota is left."""
    try:
        remaining = int(headers["X-RateLimit-Remaining"])
        limit = int(headers["X-RateLimit-Limit"])
    except (KeyError, TypeError, ValueError):
        return None
    if remaining >= limit * 0.1:
        return None
    message = f"Rate limit warning: {remaining}/{limit} requests remaining"
    logger.warning("Ensembl: %s", message)
    return message


async def request_ensembl(
    path: str,
    *,
    params: Optional[Mapping[str, str]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    max_wait: float = INTERACTIVE_MAX_WAIT,
    max_attempts: Optional[int] = None,
    backoff: Optional[float] = None,
    limiter: Optional[RateLimiter] = None,
) -> Any:
    """Send one request and return the decoded JSON body.

    Args:
        path: Path below the base URL. Variable parts must already be quoted.
        params: Query parameters.
        json_body: Sent as POST when given, otherwise the request is a GET.
        max_wait: Longest pause before a retry. A ``Retry-After`` above it is
            reported to the caller at once instead of being waited out.
        max_attempts: Number of attempts (default from the settings).
        backoff: Delay before the first retry (default from the settings).
        limiter: Rate limiter (default: the shared Ensembl limiter).

    Raises:
        VEPNotFoundError: Ensembl rejected the input (400 or 404).
        VEPRateLimitError: 429, and the requested pause is too long.
        VEPTimeoutError: No answer in time, after all retries.
        VEPAPIError: Any other failure, after retries where they can help.
    """
    config = settings.external_apis.vep
    limiter = limiter or get_ensembl_limiter()
    attempts = max(1, config.max_retries if max_attempts is None else max_attempts)
    delays = RetryConfig(
        base_delay=config.retry_backoff_factor if backoff is None else backoff,
        max_delay=max_wait,
    )
    url = f"{config.base_url}{path}"
    options: Dict[str, Any] = {
        "params": dict(params or {}),
        "headers": {"Content-Type": "application/json"},
        "timeout": config.timeout_seconds,
    }

    for attempt in range(attempts):
        await limiter.acquire()
        delay = delays.calculate_delay(attempt)
        error: VEPError
        try:
            async with httpx.AsyncClient() as client:
                if json_body is None:
                    response = await client.get(url, **options)
                else:
                    response = await client.post(url, json=json_body, **options)
            if response.status_code == 200:
                warn_if_quota_is_low(response.headers)
                return response.json()
        except httpx.TimeoutException:
            error = VEPTimeoutError("Ensembl did not answer in time")
        except httpx.RequestError as exc:
            error = VEPAPIError(f"Ensembl connection failed: {type(exc).__name__}")
        except ValueError as exc:
            raise VEPAPIError("Ensembl sent an unreadable response") from exc
        else:
            status = response.status_code
            if status in (400, 404):
                raise VEPNotFoundError(f"Ensembl rejected the input (HTTP {status})")
            if status == 429:
                delay = parse_retry_after(response.headers)
                error = VEPRateLimitError(
                    f"Ensembl rate limit reached, retry after {delay:g} seconds",
                    retry_after=delay,
                )
                if delay > max_wait:
                    raise error
            elif status in _TRANSIENT_STATUS:
                error = VEPAPIError(f"Ensembl server error: HTTP {status}")
            else:
                raise VEPAPIError(f"Unexpected Ensembl response: HTTP {status}")

        if attempt == attempts - 1:
            raise error
        logger.warning(
            "%s. Retrying in %.1fs (attempt %s/%s)", error, delay, attempt + 1, attempts
        )
        await asyncio.sleep(delay)

    raise AssertionError("unreachable: the last attempt returns or raises")
