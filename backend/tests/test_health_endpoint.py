"""Tests for readiness and liveness endpoints."""

import pytest

from app.core.version import APP_VERSION, PHENOPACKET_SCHEMA_VERSION


async def _resolved(value):
    """Return a value from an awaitable helper for monkeypatched checks."""
    return value


@pytest.mark.asyncio
async def test_livez_reports_process_alive(async_client):
    """The liveness endpoint should stay lightweight and always return 200."""
    response = await async_client.get("/livez")

    assert response.status_code == 200
    assert response.json()["status"] == "alive"


@pytest.mark.asyncio
async def test_health_reports_ready_when_dependencies_are_healthy(
    async_client, monkeypatch
):
    """Readiness should report healthy when DB and cache checks pass."""
    monkeypatch.setattr("app.main._database_ready", lambda: _resolved((True, None)))
    monkeypatch.setattr("app.main._cache_ready", lambda: _resolved((True, None)))

    response = await async_client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "version": APP_VERSION,
        "phenopackets_schema": PHENOPACKET_SCHEMA_VERSION,
        "ready": True,
        "dependencies": {
            "database": {"ready": True, "error": None},
            "cache": {"ready": True, "backend": "redis", "error": None},
        },
    }


@pytest.mark.asyncio
async def test_health_reports_not_ready_when_a_dependency_fails(
    async_client, monkeypatch
):
    """Readiness should return 503 with machine-readable dependency failures."""
    monkeypatch.setattr(
        "app.main._database_ready", lambda: _resolved((False, "db down"))
    )
    monkeypatch.setattr("app.main._cache_ready", lambda: _resolved((True, None)))

    response = await async_client.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["ready"] is False
    assert body["dependencies"]["database"] == {"ready": False, "error": "db down"}
    assert body["dependencies"]["cache"] == {
        "ready": True,
        "backend": "redis",
        "error": None,
    }


@pytest.mark.asyncio
async def test_health_live_reports_process_alive(async_client):
    """The /health/live endpoint should report process liveness with 200."""
    response = await async_client.get("/health/live")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "alive"
    assert data["version"] == APP_VERSION
    assert data["phenopackets_schema"] == PHENOPACKET_SCHEMA_VERSION


@pytest.mark.asyncio
async def test_health_ready_reports_ready_when_healthy(async_client, monkeypatch):
    """The /health/ready endpoint should return 200 when all dependencies pass."""
    monkeypatch.setattr("app.main._database_ready", lambda: _resolved((True, None)))
    monkeypatch.setattr("app.main._cache_ready", lambda: _resolved((True, None)))

    response = await async_client.get("/health/ready")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["ready"] is True
    assert data["dependencies"]["database"]["ready"] is True
    assert data["dependencies"]["cache"]["ready"] is True


@pytest.mark.asyncio
async def test_health_ready_reports_503_on_redis_failure(async_client, monkeypatch):
    """The /health/ready endpoint should return 503 when Redis check fails."""
    monkeypatch.setattr("app.main._database_ready", lambda: _resolved((True, None)))
    monkeypatch.setattr(
        "app.main._cache_ready", lambda: _resolved((False, "Redis connection refused"))
    )

    response = await async_client.get("/health/ready")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["ready"] is False
    assert data["dependencies"]["cache"]["ready"] is False
    assert data["dependencies"]["cache"]["error"] == "Redis connection refused"


@pytest.mark.asyncio
async def test_cache_ready_checks_redis_ping(monkeypatch):
    """_cache_ready pings Redis and keeps the driver's message out of the result."""
    from unittest.mock import AsyncMock, MagicMock

    from app.core.cache import cache
    from app.main import _cache_ready

    mock_redis = MagicMock()
    mock_redis.ping = AsyncMock(return_value=True)

    monkeypatch.setattr(cache, "_connected", True)
    monkeypatch.setattr(cache, "_redis", mock_redis)

    ready, error = await _cache_ready()
    assert ready is True
    assert error is None
    mock_redis.ping.assert_awaited_once()

    # When ping raises
    mock_redis.ping = AsyncMock(side_effect=ConnectionError("Connection lost"))
    ready, error = await _cache_ready()
    assert ready is False
    assert error == "unavailable"


@pytest.mark.asyncio
async def test_health_does_not_leak_database_error(async_client, monkeypatch, caplog):
    """The public endpoint hides the driver's message; the log keeps it."""
    from unittest.mock import MagicMock

    engine = MagicMock()
    engine.connect.side_effect = OSError('password failed for user "hnf1b_user"')
    monkeypatch.setattr("app.main.engine", engine)

    response = await async_client.get("/health")

    assert response.status_code == 503
    assert response.json()["dependencies"]["database"] == {
        "ready": False,
        "error": "unavailable",
    }
    assert "hnf1b_user" not in response.text
    assert "hnf1b_user" in caplog.text
