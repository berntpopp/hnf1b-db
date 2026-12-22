"""Unit tests for the token-bucket rate limiter (Task 3b).

All tests are pure in-process and require no Redis or external services.
The clock is injected to ensure fully deterministic behaviour.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from hnf1b_mcp.server_ratelimit import (
    HEAVY_TOOLS,
    RateLimiter,
    _TokenBucket,
)


async def _allowed(limiter: RateLimiter, tool: str, calls: int) -> int:
    """Return how many of *calls* back-to-back calls are allowed."""
    return sum([await limiter.check(tool) is None for _ in range(calls)])


# ---------------------------------------------------------------------------
# _TokenBucket unit tests
# ---------------------------------------------------------------------------


class TestTokenBucket:
    def test_full_bucket_allows_first_request(self):
        clock_val = [0.0]
        bucket = _TokenBucket(capacity=5.0, rate=1.0, clock=lambda: clock_val[0])
        assert bucket.consume() is True

    def test_empty_bucket_blocks(self):
        clock_val = [0.0]
        bucket = _TokenBucket(capacity=3.0, rate=1.0, clock=lambda: clock_val[0])
        assert bucket.consume() is True
        assert bucket.consume() is True
        assert bucket.consume() is True
        # Fourth request — bucket exhausted.
        assert bucket.consume() is False

    def test_refill_over_time(self):
        clock_val = [0.0]
        bucket = _TokenBucket(capacity=2.0, rate=2.0, clock=lambda: clock_val[0])
        # Drain the bucket.
        assert bucket.consume() is True
        assert bucket.consume() is True
        assert bucket.consume() is False
        # Advance clock by 1 second: should get 2 new tokens (at 2 rps).
        clock_val[0] = 1.0
        assert bucket.consume() is True
        assert bucket.consume() is True
        assert bucket.consume() is False

    def test_refill_capped_at_capacity(self):
        clock_val = [0.0]
        bucket = _TokenBucket(capacity=5.0, rate=5.0, clock=lambda: clock_val[0])
        # Drain partially.
        assert bucket.consume() is True
        # Advance far into the future: bucket should be capped at capacity.
        clock_val[0] = 100.0
        assert bucket.available == pytest.approx(5.0)

    def test_partial_refill(self):
        clock_val = [0.0]
        bucket = _TokenBucket(capacity=10.0, rate=1.0, clock=lambda: clock_val[0])
        # Consume all 10 tokens.
        for _ in range(10):
            assert bucket.consume() is True
        assert bucket.consume() is False
        # Advance 5 seconds — get 5 tokens back.
        clock_val[0] = 5.0
        for _ in range(5):
            assert bucket.consume() is True
        assert bucket.consume() is False

    def test_available_property(self):
        clock_val = [0.0]
        bucket = _TokenBucket(capacity=4.0, rate=2.0, clock=lambda: clock_val[0])
        bucket.consume()
        bucket.consume()
        assert bucket.available == pytest.approx(2.0)
        clock_val[0] = 1.0
        # After 1 second at rate=2: 2 existing + 2 refilled = 4, capped at 4.
        assert bucket.available == pytest.approx(4.0)


# ---------------------------------------------------------------------------
# RateLimiter — global bucket
# ---------------------------------------------------------------------------


class TestRateLimiterGlobal:
    async def test_allow_within_global_budget(self):
        clock_val = [0.0]
        limiter = RateLimiter(
            global_rps=10.0,
            client_rps=10_000.0,
            tool_capacity=100.0,
            heavy_tool_capacity=100.0,
            clock=lambda: clock_val[0],
        )
        # Should allow at least 10 calls (capacity = 2×rps = 20).
        for _ in range(10):
            assert await limiter.check("hnf1b_search") is None

    async def test_blocks_past_global_budget(self):
        clock_val = [0.0]
        limiter = RateLimiter(
            global_rps=5.0,
            client_rps=10_000.0,
            # Capacity = 2×5 = 10 tokens.
            tool_capacity=100.0,
            heavy_tool_capacity=100.0,
            clock=lambda: clock_val[0],
        )
        # Drain 10 global tokens (capacity = 10).
        allowed = await _allowed(limiter, "hnf1b_search", 20)
        assert allowed == 10  # global capacity = 2×rps = 10

    async def test_global_refills_over_time(self):
        clock_val = [0.0]
        limiter = RateLimiter(
            global_rps=2.0,
            client_rps=10_000.0,
            # capacity = 2×2 = 4 tokens.
            tool_capacity=100.0,
            heavy_tool_capacity=100.0,
            clock=lambda: clock_val[0],
        )
        # Drain global bucket (4 tokens).
        while await limiter.check("hnf1b_search") is None:
            pass
        # After 2 seconds at 2 rps → 4 tokens back.
        clock_val[0] = 2.0
        assert await limiter.check("hnf1b_search") is None


# ---------------------------------------------------------------------------
# RateLimiter — per-tool budgets
# ---------------------------------------------------------------------------


class TestRateLimiterPerTool:
    async def test_per_tool_blocks_independently(self):
        clock_val = [0.0]
        limiter = RateLimiter(
            global_rps=1000.0,
            client_rps=10_000.0,  # large — never the bottleneck here
            tool_capacity=3.0,
            heavy_tool_capacity=3.0,
            clock=lambda: clock_val[0],
        )
        # Drain the per-tool bucket for search (3 tokens).
        assert await limiter.check("hnf1b_search") is None
        assert await limiter.check("hnf1b_search") is None
        assert await limiter.check("hnf1b_search") is None
        assert await limiter.check("hnf1b_search") == "tool"
        # A different tool is unaffected.
        assert await limiter.check("hnf1b_get_capabilities") is None

    async def test_heavy_tool_capacity_smaller_than_standard(self):
        clock_val = [0.0]
        heavy_cap = 3.0
        standard_cap = 10.0
        limiter = RateLimiter(
            global_rps=1000.0,
            client_rps=10_000.0,
            tool_capacity=standard_cap,
            heavy_tool_capacity=heavy_cap,
            clock=lambda: clock_val[0],
        )
        heavy_tool = next(iter(HEAVY_TOOLS))
        # Drain heavy tool budget.
        heavy_allowed = await _allowed(limiter, heavy_tool, 20)
        assert heavy_allowed == int(heavy_cap)

        # A standard tool still has a larger budget.
        # (We need a fresh limiter to not interfere with global bucket.)
        limiter2 = RateLimiter(
            global_rps=1000.0,
            client_rps=10_000.0,
            tool_capacity=standard_cap,
            heavy_tool_capacity=heavy_cap,
            clock=lambda: clock_val[0],
        )
        standard_allowed = await _allowed(limiter2, "hnf1b_search", 50)
        assert standard_allowed == int(standard_cap)
        assert heavy_allowed < standard_allowed

    def test_heavy_tools_are_in_set(self):
        assert "hnf1b_get_statistics" in HEAVY_TOOLS
        assert "hnf1b_get_individuals" in HEAVY_TOOLS

    async def test_per_tool_refills_over_time(self):
        clock_val = [0.0]
        limiter = RateLimiter(
            global_rps=1000.0,
            client_rps=10_000.0,
            tool_capacity=2.0,
            heavy_tool_capacity=2.0,
            clock=lambda: clock_val[0],
        )
        # Drain per-tool bucket for statistics.
        while await limiter.check("hnf1b_get_statistics") is None:
            pass
        # Advance the clock so the per-tool bucket refills.
        clock_val[0] = 2.0
        assert await limiter.check("hnf1b_get_statistics") is None


# ---------------------------------------------------------------------------
# RateLimiter — no-Redis path
# ---------------------------------------------------------------------------


class TestRateLimiterNoRedis:
    async def test_works_without_redis_url(self):
        limiter = RateLimiter(global_rps=50.0, redis_url=None)
        assert await limiter.check("hnf1b_get_capabilities") is None


# ---------------------------------------------------------------------------
# Default limits are generous enough for tests
# ---------------------------------------------------------------------------


class TestDefaultLimitsAreGenerousEnough:
    async def test_default_global_rps_is_high(self):
        """Default global_rps must not throttle normal test/interactive use.

        With default global_rps=100 and global capacity=200, the per-tool
        budget (DEFAULT_TOOL_CAPACITY=30) is the first constraint.  20 back-to-
        back calls on a single tool should always be allowed.
        """
        limiter = RateLimiter()  # uses defaults: global_rps=100.0
        # Should allow at least 20 calls instantly without global throttling.
        allowed = await _allowed(limiter, "hnf1b_search", 20)
        assert allowed == 20

    async def test_heavy_tools_default_budget_is_reasonable(self):
        """Heavy tool default budget (10) should allow normal use."""
        limiter = RateLimiter()
        heavy_tool = "hnf1b_get_statistics"
        # Default heavy_tool_capacity = 10; must allow at least 5 back-to-back.
        allowed = await _allowed(limiter, heavy_tool, 5)
        assert allowed == 5


# ---------------------------------------------------------------------------
# Per-client budgets
# ---------------------------------------------------------------------------


class TestRateLimiterPerClient:
    async def test_one_client_cannot_exhaust_another(self):
        limiter = RateLimiter(client_rps=1.0, clock=lambda: 0.0)  # burst 4
        results = [await limiter.check("hnf1b_search", "a") for _ in range(6)]
        assert results == [None, None, None, None, "client", "client"]
        assert await limiter.check("hnf1b_search", "b") is None

    async def test_refused_calls_do_not_use_up_the_global_budget(self):
        limiter = RateLimiter(global_rps=5.0, client_rps=1.0, clock=lambda: 0.0)
        for _ in range(100):
            await limiter.check("hnf1b_search", "greedy")
        # Global burst 10, of which the greedy client got its own 4.
        assert await limiter.check("hnf1b_search", "b") is None
        assert limiter._global_bucket.available == 5.0

    async def test_tool_budget_is_per_client(self):
        limiter = RateLimiter(client_rps=1000.0, tool_capacity=1.0, clock=lambda: 0.0)
        assert await limiter.check("hnf1b_search", "a") is None
        assert await limiter.check("hnf1b_search", "a") == "tool"
        assert await limiter.check("hnf1b_search", "b") is None

    async def test_invented_tool_names_create_no_buckets(self):
        limiter = RateLimiter(
            client_rps=10_000.0, known_tools=frozenset({"hnf1b_search"})
        )
        for i in range(500):
            await limiter.check(f"nope-{i}", "a")
        await limiter.check("hnf1b_search", "a")
        assert list(limiter._clients["a"].tools) == ["hnf1b_search"]

    async def test_number_of_tracked_clients_is_bounded(self):
        limiter = RateLimiter(max_clients=3, global_rps=10_000.0)
        for i in range(50):
            await limiter.check("hnf1b_search", f"client-{i}")
        assert list(limiter._clients) == ["client-47", "client-48", "client-49"]


# ---------------------------------------------------------------------------
# Redis: shared counters, and what happens when Redis fails
# ---------------------------------------------------------------------------


class _FakePipeline:
    def __init__(self, redis: _FakeRedis) -> None:
        self._redis = redis

    async def __aenter__(self) -> _FakePipeline:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def incr(self, key: str) -> None:
        self._key = key

    def expire(self, key: str, seconds: int) -> None:
        self._redis.expiries[key] = seconds

    async def execute(self) -> list[object]:
        self._redis.calls += 1
        if self._redis.hangs:
            await asyncio.sleep(60)
        if self._redis.fails:
            raise ConnectionError("redis is down")
        counts = self._redis.counts
        counts[self._key] = counts.get(self._key, 0) + 1
        return [counts[self._key], True]


class _FakeRedis:
    def __init__(self, *, fails: bool = False, hangs: bool = False) -> None:
        self.fails = fails
        self.hangs = hangs
        self.calls = 0
        self.counts: dict[str, int] = {}
        self.expiries: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> _FakePipeline:
        return _FakePipeline(self)


class TestRateLimiterRedis:
    async def test_counters_are_shared_between_processes(self, monkeypatch):
        monkeypatch.setattr("hnf1b_mcp.server_ratelimit.time.time", lambda: 1000.0)
        redis = _FakeRedis()
        first, second = RateLimiter(client_rps=1.0), RateLimiter(client_rps=1.0)
        first._redis = second._redis = redis
        results = [
            await (first if i % 2 else second).check("hnf1b_search", "a")
            for i in range(12)
        ]
        # 1 rps over a 10 s window, counted together.
        assert results == [None] * 10 + ["client", "client"]
        assert all(redis.expiries.values())
        assert not any(
            "a" == key.split(":")[3] for key in redis.counts if "client" in key
        )

    async def test_failure_falls_back_to_the_in_process_limit(self):
        limiter = RateLimiter(client_rps=1.0, clock=lambda: 0.0)
        limiter._redis = redis = _FakeRedis(fails=True)
        results = [await limiter.check("hnf1b_search", "a") for _ in range(6)]
        assert results == [None] * 4 + ["client"] * 2
        # Asked once, then left alone for a while instead of failing every call.
        assert redis.calls == 1

    async def test_redis_is_retried_after_the_pause(self):
        now = [0.0]
        limiter = RateLimiter(clock=lambda: now[0])
        limiter._redis = redis = _FakeRedis(fails=True)
        await limiter.check("hnf1b_search", "a")
        redis.fails = False
        now[0] = 60.0
        await limiter.check("hnf1b_search", "a")
        assert redis.calls == 3  # the failure, then client + global counters

    async def test_hanging_redis_does_not_stall_the_event_loop(self):
        limiter = RateLimiter()
        limiter._redis = _FakeRedis(hangs=True)
        ticks = 0

        async def tick() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        ticker = asyncio.create_task(tick())
        started = time.monotonic()
        assert await limiter.check("hnf1b_search", "a") is None
        ticker.cancel()
        assert time.monotonic() - started < 2.0
        assert ticks > 5

    async def test_unreachable_redis_url_is_survivable(self):
        limiter = RateLimiter(client_rps=1.0, redis_url="redis://127.0.0.1:1/0")
        assert await limiter.check("hnf1b_search", "a") is None
        await limiter.aclose()

    async def test_malformed_redis_url_is_survivable(self):
        limiter = RateLimiter(redis_url="not a url")
        assert await limiter.check("hnf1b_search", "a") is None
        await limiter.aclose()
