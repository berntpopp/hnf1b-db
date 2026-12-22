"""Tests for the shared outbound rate limiter."""

from __future__ import annotations

import asyncio

import pytest

from app.services import rate_limiter
from app.services.rate_limiter import RateLimiter, get_limiter


@pytest.fixture
def clock(monkeypatch):
    """Freeze the limiter clock so that reservations are exact."""
    now = {"t": 1000.0}
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: now["t"])
    return now


def test_concurrent_reservations_never_exceed_the_rate(clock):
    """Waiters are spread over later windows instead of waking together."""
    limiter = RateLimiter(15)
    delays = [limiter._reserve() for _ in range(200)]
    for start in delays:
        in_window = [d for d in delays if start <= d < start + 1.0 - 1e-9]
        assert len(in_window) <= 15
    assert max(delays) == pytest.approx(13.0)


def test_fractional_rates_are_respected(clock):
    """2.5 requests per second means two starts per 0.8 seconds."""
    limiter = RateLimiter(2.5)
    delays = [limiter._reserve() for _ in range(5)]
    assert delays == pytest.approx([0.0, 0.0, 0.8, 0.8, 1.6])


def test_idle_time_restores_the_burst(clock):
    """After an idle window a full burst may start again."""
    limiter = RateLimiter(2)
    assert [limiter._reserve() for _ in range(3)] == pytest.approx([0, 0, 1])
    clock["t"] += 10
    assert [limiter._reserve() for _ in range(2)] == [0, 0]


def test_rate_must_be_positive():
    """A zero rate would divide by zero on first use."""
    with pytest.raises(ValueError):
        RateLimiter(0)


def test_same_upstream_shares_one_limiter():
    """All clients of one upstream draw from the same budget."""
    assert get_limiter("x", 3) is get_limiter("x", 3)
    assert get_limiter("x", 3) is not get_limiter("y", 3)


@pytest.mark.asyncio
async def test_acquire_sleeps_only_when_the_window_is_full(monkeypatch):
    """The first burst is free; the next caller waits for its slot."""
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    limiter = RateLimiter(2)
    for _ in range(3):
        await limiter.acquire()
    assert len(slept) == 1
    assert 0 < slept[0] <= 1.0
