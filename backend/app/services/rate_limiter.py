"""Process-wide limiters for calls to external APIs.

Every client of one upstream shares one limiter, because the upstream counts
requests per server and not per Python object. Use the ``get_*_limiter``
functions instead of building a :class:`RateLimiter` per client.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Deque, Dict, Tuple

from app.core.config import settings


class RateLimiter:
    """Sliding-window limiter that hands out reserved start times.

    A caller reserves its slot under a lock and then sleeps until that slot
    outside the lock. Waiters therefore wake one after another at the allowed
    rate and never as a group. The lock is a thread lock held only for
    arithmetic, so one instance works across event loops.

    Rates below one per second and fractional rates are supported: at most
    ``burst`` requests start in any window of ``burst / rate`` seconds.
    """

    def __init__(self, requests_per_second: float) -> None:
        """Create a limiter for *requests_per_second* (must be positive)."""
        if requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        self._requests_per_second = requests_per_second
        self._burst = max(1, int(requests_per_second))
        self._window = self._burst / requests_per_second
        self._slots: Deque[float] = deque(maxlen=self._burst)
        self._lock = threading.Lock()

    def _reserve(self) -> float:
        """Reserve the next free slot and return the seconds until it starts."""
        with self._lock:
            now = time.monotonic()
            slot = now
            if len(self._slots) == self._burst:
                slot = max(now, self._slots[0] + self._window)
            self._slots.append(slot)
        return slot - now

    async def acquire(self) -> None:
        """Wait until this caller may start one request."""
        delay = self._reserve()
        if delay > 0:
            await asyncio.sleep(delay)


_limiters: Dict[Tuple[str, float], RateLimiter] = {}


def get_limiter(name: str, requests_per_second: float) -> RateLimiter:
    """Return the shared limiter for the upstream *name* at this rate."""
    return _limiters.setdefault(
        (name, requests_per_second), RateLimiter(requests_per_second)
    )


def reset_limiters() -> None:
    """Forget all reservations (test isolation)."""
    _limiters.clear()


def get_ensembl_limiter() -> RateLimiter:
    """Limiter for the Ensembl REST API (VEP, Variant Recoder)."""
    return get_limiter("ensembl", settings.rate_limiting.vep.requests_per_second)


def get_ncbi_limiter() -> RateLimiter:
    """Limiter for NCBI E-utilities and the PMC ID converter."""
    pubmed = settings.rate_limiting.pubmed
    rate = (
        pubmed.requests_per_second_with_key
        if settings.PUBMED_API_KEY
        else pubmed.requests_per_second_without_key
    )
    return get_limiter("ncbi", rate)


def get_pubtator_limiter() -> RateLimiter:
    """Limiter for the PubTator3 export API."""
    return get_limiter(
        "pubtator3", settings.external_apis.pubtator3.requests_per_second
    )


def get_europepmc_limiter() -> RateLimiter:
    """Limiter for the Europe PMC REST API."""
    return get_limiter(
        "europepmc", settings.external_apis.europepmc.requests_per_second
    )
