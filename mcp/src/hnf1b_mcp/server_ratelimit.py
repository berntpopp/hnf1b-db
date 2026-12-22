"""Layered rate limiter for the HNF1B MCP server.

Every tool call is checked, in this order, against:

1. the calling **client's** requests-per-second budget,
2. that client's burst budget for the **tool** (smaller for heavy tools),
3. the **global** requests-per-second ceiling of the whole server.

The global budget comes last on purpose: a call that is refused for its own
client never uses up capacity that belongs to everybody.

All budgets are in-process token buckets, deterministic when a clock is
injected. With a Redis URL the client and global budgets are counted in Redis
instead, so several server processes share them; whenever Redis does not answer
in time the in-process buckets take over.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Literal

logger = logging.getLogger(__name__)

#: Heavy tools that carry a smaller per-tool burst budget.
HEAVY_TOOLS: frozenset[str] = frozenset(
    {"hnf1b_get_statistics", "hnf1b_get_individuals"}
)

DEFAULT_CLIENT_RPS: float = 5.0
DEFAULT_TOOL_CAPACITY: float = 30.0  # standard tool burst budget, per client
HEAVY_TOOL_CAPACITY: float = 10.0  # heavy tool burst budget, per client

#: A client may briefly exceed its rate by this many seconds' worth of calls, so
#: an agent firing a batch of parallel calls is not throttled.
_CLIENT_BURST_SECONDS = 4.0
_GLOBAL_BURST_SECONDS = 2.0

#: Clients whose buckets are kept; the least recently seen are forgotten first.
MAX_TRACKED_CLIENTS = 10_000

_REDIS_TIMEOUT_SECONDS = 0.25
#: After a Redis failure, stay in-process this long instead of waiting again.
_REDIS_RETRY_SECONDS = 15.0
_REDIS_WINDOW_SECONDS = 10

#: Which budget refused a call; ``None`` means the call is allowed.
Refusal = Literal["client", "tool", "global"]


class _TokenBucket:
    """A single token-bucket with capacity and refill rate.

    Tokens are refilled continuously at *rate* tokens/second up to *capacity*.
    Each call to :meth:`consume` removes *cost* tokens and returns whether the
    bucket had enough.

    Args:
        capacity: Maximum number of tokens the bucket can hold.
        rate: Refill rate in tokens per second.
        clock: Monotonic clock callable (injectable for deterministic tests).
    """

    __slots__ = ("_capacity", "_rate", "_clock", "_tokens", "_last_refill")

    def __init__(
        self,
        capacity: float,
        rate: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._capacity = capacity
        self._rate = rate
        self._clock = clock
        self._tokens: float = capacity
        self._last_refill: float = clock()

    def _refill(self) -> None:
        """Add tokens proportional to elapsed time since last refill."""
        now = self._clock()
        elapsed = now - self._last_refill
        self._last_refill = now
        self._tokens = min(
            self._capacity,
            self._tokens + elapsed * self._rate,
        )

    def consume(self, cost: float = 1.0) -> bool:
        """Attempt to consume *cost* tokens.

        Args:
            cost: Number of tokens to consume (default 1).

        Returns:
            ``True`` when the bucket had enough tokens; ``False`` otherwise
            (the bucket is not modified on failure).
        """
        self._refill()
        if self._tokens >= cost:
            self._tokens -= cost
            return True
        return False

    @property
    def available(self) -> float:
        """Current token count (after refill)."""
        self._refill()
        return self._tokens


class _ClientBuckets:
    """The buckets of one client: its overall rate and one per tool used."""

    __slots__ = ("rate", "tools")

    def __init__(self, rate: _TokenBucket) -> None:
        self.rate = rate
        self.tools: dict[str, _TokenBucket] = {}


class RateLimiter:
    """Per-client, per-tool and global rate limiter (see the module docstring)."""

    def __init__(
        self,
        global_rps: float = 100.0,
        client_rps: float = DEFAULT_CLIENT_RPS,
        tool_capacity: float = DEFAULT_TOOL_CAPACITY,
        heavy_tool_capacity: float = HEAVY_TOOL_CAPACITY,
        heavy_tools: frozenset[str] = HEAVY_TOOLS,
        known_tools: frozenset[str] | None = None,
        max_clients: int = MAX_TRACKED_CLIENTS,
        clock: Callable[[], float] = time.monotonic,
        redis_url: str | None = None,
    ) -> None:
        """Initialise the layered rate limiter.

        Args:
            global_rps: Server-wide requests-per-second ceiling.
            client_rps: Requests-per-second budget of a single client.
            tool_capacity: Burst budget for standard tools, per client.
            heavy_tool_capacity: Burst budget for heavy tools, per client.
            heavy_tools: Set of tool names treated as heavy.
            known_tools: Tool names that get a bucket of their own. A caller can
                send any string as a tool name, so other names only count
                towards the client and global budgets. ``None`` accepts all.
            max_clients: Number of clients whose buckets are kept.
            clock: Monotonic clock callable (injectable for tests).
            redis_url: Optional Redis URL to share client and global counters.
        """
        self._global_rps = global_rps
        self._client_rps = client_rps
        self._tool_capacity = tool_capacity
        self._heavy_tool_capacity = heavy_tool_capacity
        self._heavy_tools = heavy_tools
        self._known_tools = known_tools
        self._max_clients = max(max_clients, 1)
        self._clock = clock

        self._global_bucket = _TokenBucket(
            capacity=max(global_rps * _GLOBAL_BURST_SECONDS, 1.0),
            rate=global_rps,
            clock=clock,
        )
        self._clients: OrderedDict[str, _ClientBuckets] = OrderedDict()

        self._redis: Any = self._create_redis(redis_url) if redis_url else None
        self._redis_retry_at: float = 0.0

    # ------------------------------------------------------------------
    # Redis counters (optional)
    # ------------------------------------------------------------------

    @staticmethod
    def _create_redis(url: str) -> Any:
        """Create the async Redis client (connects lazily), or ``None``."""
        try:
            from redis.asyncio import Redis
            from redis.asyncio.retry import Retry
            from redis.backoff import NoBackoff

            return Redis.from_url(
                url,
                socket_timeout=_REDIS_TIMEOUT_SECONDS,
                socket_connect_timeout=_REDIS_TIMEOUT_SECONDS,
                # The default retries with a growing delay inside every call.
                retry=Retry(NoBackoff(), 0),
            )
        except Exception:  # noqa: BLE001 - e.g. a malformed URL
            logger.exception("Redis rate limiting disabled; using in-process limits")
            return None

    async def _redis_within(self, scope: str, rps: float) -> bool | None:
        """Count one call in the current Redis window.

        Returns:
            Whether the count is within *rps*, or ``None`` when Redis did not
            answer and the in-process bucket has to decide.
        """
        if self._redis is None or self._clock() < self._redis_retry_at:
            return None
        window = int(time.time()) // _REDIS_WINDOW_SECONDS
        key = f"hnf1b_mcp:ratelimit:{scope}:{window}"
        try:
            async with asyncio.timeout(2 * _REDIS_TIMEOUT_SECONDS):
                async with self._redis.pipeline(transaction=False) as pipe:
                    pipe.incr(key)
                    pipe.expire(key, 2 * _REDIS_WINDOW_SECONDS)
                    count, _ = await pipe.execute()
        except Exception as exc:  # noqa: BLE001 - any failure means "fall back"
            self._redis_retry_at = self._clock() + _REDIS_RETRY_SECONDS
            logger.warning("Redis rate limiting unavailable, using in-process: %r", exc)
            return None
        return int(count) <= max(int(rps * _REDIS_WINDOW_SECONDS), 1)

    # ------------------------------------------------------------------
    # In-process buckets
    # ------------------------------------------------------------------

    def _buckets_for(self, client: str) -> _ClientBuckets:
        """Return (or create) the buckets of *client*, evicting the oldest."""
        buckets = self._clients.get(client)
        if buckets is None:
            buckets = _ClientBuckets(
                _TokenBucket(
                    capacity=max(self._client_rps * _CLIENT_BURST_SECONDS, 1.0),
                    rate=self._client_rps,
                    clock=self._clock,
                )
            )
            self._clients[client] = buckets
            if len(self._clients) > self._max_clients:
                self._clients.popitem(last=False)
        else:
            self._clients.move_to_end(client)
        return buckets

    def _tool_within(self, buckets: _ClientBuckets, tool_name: str) -> bool:
        """Consume from the client's bucket for *tool_name* (if it has one)."""
        if self._known_tools is not None and tool_name not in self._known_tools:
            return True
        bucket = buckets.tools.get(tool_name)
        if bucket is None:
            capacity = (
                self._heavy_tool_capacity
                if tool_name in self._heavy_tools
                else self._tool_capacity
            )
            bucket = buckets.tools[tool_name] = _TokenBucket(
                capacity=capacity,
                rate=capacity / 2.0,  # refill at half-capacity per second
                clock=self._clock,
            )
        return bucket.consume()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def check(self, tool_name: str, client: str = "local") -> Refusal | None:
        """Count one call and say which budget, if any, refuses it.

        Args:
            tool_name: The MCP tool name being invoked.
            client: Key of the calling client (its address).

        Returns:
            ``None`` when the call is allowed, else the exhausted budget.
        """
        buckets = self._buckets_for(client)

        # The address itself is not needed in Redis, only a stable key for it.
        digest = hashlib.sha256(client.encode()).hexdigest()[:16]
        within = await self._redis_within(f"client:{digest}", self._client_rps)
        if within is None:
            within = buckets.rate.consume()
        if not within:
            return "client"

        if not self._tool_within(buckets, tool_name):
            return "tool"

        within = await self._redis_within("global", self._global_rps)
        if within is None:
            within = self._global_bucket.consume()
        return None if within else "global"

    async def aclose(self) -> None:
        """Close the Redis connections, if any."""
        if self._redis is not None:
            await self._redis.aclose()
