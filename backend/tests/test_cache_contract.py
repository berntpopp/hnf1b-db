"""Tests for the Redis fallback contract."""

import os
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.core.cache import CacheService, InMemoryCache
from app.core.config import EmailConfig, Settings, YamlConfig


def build_yaml_config(*, email_backend: str = "console") -> YamlConfig:
    """Build a minimal YAML config for settings tests."""
    return YamlConfig(email=EmailConfig(backend=email_backend))


@pytest.mark.asyncio
async def test_development_redis_failure_uses_in_memory_fallback():
    """Development permits Redis fallback when Redis is unavailable."""
    cache = CacheService()
    with patch(
        "app.core.config.load_yaml_config",
        lambda: build_yaml_config(email_backend="console"),
    ):
        settings = Settings(
            JWT_SECRET="test-secret",
            ADMIN_PASSWORD="test-admin-password",
            environment="development",
            AUTH_COOKIE_SECURE=False,
            enable_dev_auth=False,
            _env_file=None,
        )
    redis_client = Mock()
    redis_client.ping = AsyncMock(side_effect=OSError("redis down"))
    redis_client.aclose = AsyncMock()

    with (
        patch("app.core.config.settings", settings),
        patch("app.core.cache.aioredis.from_url", return_value=redis_client),
    ):
        await cache.connect("redis://example.test:6379/0")

    assert cache.is_connected is False
    await cache.set("key", "value", ttl=60)
    assert await cache.get("key") == "value"
    redis_client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_production_redis_failure_raises_and_disables_fallback():
    """Production refuses startup when Redis is unavailable."""
    cache = CacheService()
    with patch(
        "app.core.config.load_yaml_config",
        lambda: build_yaml_config(email_backend="smtp"),
    ):
        settings = Settings(
            JWT_SECRET="0123456789abcdef" * 4,
            ADMIN_PASSWORD="test-admin-password",
            environment="production",
            AUTH_COOKIE_SECURE=True,
            SMTP_HOST="smtp.example.test",
            SMTP_USERNAME="smtp-user",
            SMTP_PASSWORD="smtp-password",
            enable_dev_auth=False,
            _env_file=None,
        )
    redis_client = Mock()
    redis_client.ping = AsyncMock(side_effect=OSError("redis down"))
    redis_client.aclose = AsyncMock()

    with (
        patch("app.core.config.settings", settings),
        patch("app.core.cache.aioredis.from_url", return_value=redis_client),
    ):
        with pytest.raises(RuntimeError, match="Redis is required"):
            await cache.connect("redis://example.test:6379/0")

    assert cache.is_connected is False
    redis_client.aclose.assert_awaited_once()


def test_fallback_counters_are_bounded():
    """A flood of client addresses must not grow memory without limit."""
    fallback = InMemoryCache(max_counters=100)
    for i in range(1000):
        fallback.incr(f"rate:{i}", ttl=60)

    assert len(fallback._counters) <= 100
    assert fallback.incr("rate:999", ttl=60) == 2  # recent ones are kept


def test_fallback_drops_expired_counters_first():
    """Live counters are only evicted when expired ones do not free enough."""
    fallback = InMemoryCache(max_counters=10)
    past = datetime.now() - timedelta(seconds=1)
    fallback.incr("live", ttl=60)
    for i in range(9):
        fallback._counters[f"old:{i}"] = (3, past)

    fallback.incr("new", ttl=60)

    assert set(fallback._counters) == {"live", "new"}


def test_fallback_window_is_fixed():
    """Like in Redis, retrying does not push the end of the window back."""
    fallback = InMemoryCache()
    fallback.incr("key", ttl=60)
    end = fallback._counters["key"][1]
    fallback.incr("key", ttl=60)
    assert fallback._counters["key"][1] == end


@pytest.mark.asyncio
async def test_redis_counter_always_expires():
    """Runs against real Redis; a counter without expiry is a permanent 429."""
    client = aioredis.from_url(
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True
    )
    try:
        await client.ping()
    except (RedisError, OSError):
        await client.aclose()
        pytest.skip("Redis is not available")

    cache = CacheService()
    cache._redis = client
    key = "test:incr-expiry"
    try:
        await client.set(key, 41)  # left behind by the old INCR-then-EXPIRE
        assert await cache.incr(key, ttl=30) == 42
        assert 0 < await client.ttl(key) <= 30

        await client.expire(key, 10)
        assert await cache.incr(key, ttl=30) == 43
        assert await client.ttl(key) <= 10
    finally:
        await client.delete(key)
        await client.aclose()
