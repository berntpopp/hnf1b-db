"""Login lockout and login hardening."""

import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.auth import password as password_module
from app.auth.password import check_password, get_password_hash
from app.core.config import settings
from app.repositories.user_repository import UserRepository

LOGIN = "/api/v2/auth/login"
PASSWORD = "TestPass123!"


async def _login(client, username, password, ip="203.0.113.1"):
    return await client.post(
        LOGIN,
        json={"username": username, "password": password},
        headers={"X-Real-IP": ip},
    )


async def _lock(db_session, user, *, minutes: int) -> None:
    user.failed_login_attempts = settings.MAX_LOGIN_ATTEMPTS
    user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    await db_session.commit()


@pytest.mark.asyncio
async def test_locked_account_does_not_confirm_a_guess(
    async_client, test_user, db_session
):
    """Right, wrong and unknown must be indistinguishable during a lockout."""
    await _lock(db_session, test_user, minutes=15)

    right = await _login(async_client, "testuser", PASSWORD)
    wrong = await _login(async_client, "testuser", "WrongPass123!")
    unknown = await _login(async_client, "nobody", "WrongPass123!")

    bodies = [
        {k: v for k, v in r.json().items() if k != "request_id"}
        for r in (right, wrong, unknown)
    ]
    assert [r.status_code for r in (right, wrong, unknown)] == [401, 401, 401]
    assert bodies[0] == bodies[1] == bodies[2]


@pytest.mark.asyncio
async def test_guessing_does_not_extend_a_lockout(async_client, test_user, db_session):
    """Otherwise anyone could keep an account locked forever."""
    await _lock(db_session, test_user, minutes=15)
    before = test_user.locked_until

    await _login(async_client, "testuser", "WrongPass123!")

    await db_session.refresh(test_user)
    assert test_user.locked_until == before


@pytest.mark.asyncio
async def test_parallel_failures_are_all_counted(
    concurrent_client, test_user, db_session
):
    """Parallel guesses must not overwrite each other's count."""
    responses = await asyncio.gather(
        *(
            _login(concurrent_client, "testuser", f"WrongPass{i}!", f"203.0.113.{i}")
            for i in range(settings.MAX_LOGIN_ATTEMPTS + 3)
        )
    )

    assert {r.status_code for r in responses} == {401}
    await db_session.refresh(test_user)
    assert test_user.failed_login_attempts == settings.MAX_LOGIN_ATTEMPTS
    assert test_user.locked_until is not None


@pytest.mark.asyncio
async def test_correct_guess_in_a_parallel_burst_is_refused(
    async_client, test_user, db_session, monkeypatch
):
    """A lock that lands while the password is being checked still applies."""

    async def lock_meanwhile(plain, hashed):
        result = await check_password(plain, hashed)
        await _lock(db_session, test_user, minutes=15)
        return result

    monkeypatch.setattr("app.api.auth_endpoints.check_password", lock_meanwhile)

    response = await _login(async_client, "testuser", PASSWORD)

    assert response.status_code == 401
    assert "set-cookie" not in response.headers


@pytest.mark.asyncio
async def test_password_reset_during_login_wins(
    async_client, test_user, db_session, monkeypatch
):
    """The old password must not open a session after it was replaced."""

    async def reset_meanwhile(plain, hashed):
        result = await check_password(plain, hashed)
        from app.database import async_session_maker

        async with async_session_maker() as other:
            repo = UserRepository(other)
            user = await repo.get_by_id(test_user.id)
            repo.set_password(user, get_password_hash("Changed!2026"))
            await other.commit()
        return result

    monkeypatch.setattr("app.api.auth_endpoints.check_password", reset_meanwhile)

    response = await _login(async_client, "testuser", PASSWORD)

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_expired_lock_restarts_the_count(async_client, test_user, db_session):
    """One typo after a lockout must not lock the account again."""
    await _lock(db_session, test_user, minutes=-1)

    assert (await _login(async_client, "testuser", "WrongPass123!")).status_code == 401
    await db_session.refresh(test_user)
    assert test_user.failed_login_attempts == 1
    assert test_user.locked_until is None

    assert (await _login(async_client, "testuser", PASSWORD)).status_code == 200


@pytest.mark.asyncio
async def test_password_reset_unlocks(async_client, test_user, db_session):
    """A user locked out by an attacker can get back in by email."""
    await _lock(db_session, test_user, minutes=15)
    requested = await async_client.post(
        "/api/v2/auth/password-reset/request", json={"email": test_user.email}
    )
    confirmed = await async_client.post(
        f"/api/v2/auth/password-reset/confirm/{requested.json()['token']}",
        json={"new_password": "Changed!2026"},
    )
    assert confirmed.status_code == 200

    assert (await _login(async_client, "testuser", "Changed!2026")).status_code == 200


@pytest.mark.asyncio
async def test_live_session_survives_lockout(async_client, auth_headers):
    """Five anonymous bad logins must not log the victim out."""
    for _ in range(settings.MAX_LOGIN_ATTEMPTS):
        await _login(async_client, "testuser", "WrongPass123!")

    response = await async_client.get("/api/v2/auth/me", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["locked_until"] is not None


@pytest.mark.asyncio
async def test_unknown_user_costs_a_password_check(async_client, monkeypatch):
    """Otherwise response time tells which usernames exist."""
    checked = []
    monkeypatch.setattr(
        password_module,
        "verify_password",
        lambda plain, hashed: checked.append(hashed) or False,
    )

    await _login(async_client, "nobody", "WrongPass123!")

    assert len(checked) == 1
    assert checked[0].startswith("$argon2id$")


@pytest.mark.asyncio
async def test_hashing_leaves_the_event_loop_free(monkeypatch):
    """A slow hash must not stall other requests."""

    def slow_verify(plain, hashed):
        time.sleep(0.3)
        return True, None

    monkeypatch.setattr(password_module, "verify_and_update_password_hash", slow_verify)
    check = asyncio.create_task(password_module.check_password("a", "b"))

    ticks = 0
    while not check.done():
        await asyncio.sleep(0.01)
        ticks += 1

    assert ticks >= 5
    assert password_module._hash_executor._max_workers == 2
