"""Refresh-token races, and what ends a session."""

import asyncio
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy import select, update

from app.auth.maintenance import prepare_auth
from app.core.config import settings
from app.models.refresh_session import RefreshSession

LOGIN = "/api/v2/auth/login"
REFRESH = "/api/v2/auth/refresh"
PASSWORD = "TestPass123!"


def _session_headers(response) -> dict[str, str]:
    """Build cookie and CSRF headers from a login or refresh response."""
    refresh = response.cookies[settings.REFRESH_COOKIE_NAME]
    csrf = response.cookies[settings.CSRF_COOKIE_NAME]
    return {
        "cookie": (
            f"{settings.REFRESH_COOKIE_NAME}={refresh}; "
            f"{settings.CSRF_COOKIE_NAME}={csrf}"
        ),
        "x-csrf-token": csrf,
    }


async def _login(client, username="testuser", password=PASSWORD):
    response = await client.post(
        LOGIN, json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    client.cookies.clear()
    return response


async def _refresh(client, headers):
    response = await client.post(REFRESH, headers=headers)
    client.cookies.clear()
    return response


async def _age_revocations(db_session, seconds: int) -> None:
    """Move every revocation into the past."""
    await db_session.execute(
        update(RefreshSession)
        .where(RefreshSession.revoked_at.is_not(None))
        .values(revoked_at=datetime.now(timezone.utc) - timedelta(seconds=seconds))
    )
    await db_session.commit()


async def _active_sessions(db_session) -> int:
    rows = await db_session.execute(
        select(RefreshSession.id).where(RefreshSession.revoked_at.is_(None))
    )
    return len(rows.all())


@pytest.mark.asyncio
async def test_parallel_refreshes_keep_the_session(
    concurrent_client, test_user, db_session
):
    """Two tabs refreshing at once: one wins, the other may retry."""
    headers = _session_headers(await _login(concurrent_client))

    responses = await asyncio.gather(
        concurrent_client.post(REFRESH, headers=headers),
        concurrent_client.post(REFRESH, headers=headers),
    )
    concurrent_client.cookies.clear()
    winner, loser = sorted(responses, key=lambda r: r.status_code)

    assert (winner.status_code, loser.status_code) == (200, 401)
    assert loser.json()["detail"]["code"] == "refresh_race"
    assert loser.json()["error_code"] == "refresh_race"
    assert "set-cookie" not in loser.headers
    assert "access_token" not in loser.text
    assert await _active_sessions(db_session) == 1

    retry = await _refresh(concurrent_client, _session_headers(winner))
    assert retry.status_code == 200


@pytest.mark.asyncio
async def test_replay_after_the_window_revokes_the_family(
    concurrent_client, test_user, db_session
):
    """Outside the window a replayed token still counts as stolen."""
    first = _session_headers(await _login(concurrent_client))
    second = _session_headers(await _refresh(concurrent_client, first))
    await _age_revocations(db_session, settings.security.refresh_race_grace_seconds + 1)

    replay = await _refresh(concurrent_client, first)

    assert replay.status_code == 401
    assert replay.json()["detail"] == "Invalid refresh token"
    assert "set-cookie" in replay.headers
    assert (await _refresh(concurrent_client, second)).status_code == 401


@pytest.mark.asyncio
async def test_only_the_direct_predecessor_is_tolerated(
    concurrent_client, test_user, db_session
):
    """A token two rotations old is a replay, even inside the window."""
    first = _session_headers(await _login(concurrent_client))
    second = _session_headers(await _refresh(concurrent_client, first))
    third = _session_headers(await _refresh(concurrent_client, second))

    replay = await _refresh(concurrent_client, first)

    assert replay.json()["detail"] == "Invalid refresh token"
    assert (await _refresh(concurrent_client, third)).status_code == 401
    assert await _active_sessions(db_session) == 0


@pytest.mark.asyncio
async def test_logged_out_token_gets_no_grace(concurrent_client, test_user):
    """Logout revokes without a successor, so there is nothing to retry with."""
    headers = _session_headers(await _login(concurrent_client))
    await concurrent_client.post("/api/v2/auth/logout", headers=headers)
    concurrent_client.cookies.clear()

    replay = await _refresh(concurrent_client, headers)

    assert replay.json()["detail"] == "Invalid refresh token"


@pytest.mark.asyncio
async def test_logout_with_just_rotated_token_ends_the_session(
    concurrent_client, test_user, db_session
):
    """Logging out in one tab must win over a refresh in another."""
    first = _session_headers(await _login(concurrent_client))
    second = _session_headers(await _refresh(concurrent_client, first))

    logout = await concurrent_client.post("/api/v2/auth/logout", headers=first)
    concurrent_client.cookies.clear()

    assert logout.status_code == 200
    assert await _active_sessions(db_session) == 0
    assert (await _refresh(concurrent_client, second)).status_code == 401


@pytest.mark.asyncio
async def test_admin_password_reset_ends_all_sessions(
    concurrent_client, test_user, admin_user
):
    """Resetting a password must lock out whoever is using the account."""
    victim = await _login(concurrent_client)
    admin = await _login(concurrent_client, "testadmin", "AdminPass123!")
    access = {"Authorization": f"Bearer {victim.json()['access_token']}"}
    assert (
        await concurrent_client.get("/api/v2/auth/me", headers=access)
    ).status_code == 200

    reset = await concurrent_client.put(
        f"/api/v2/auth/users/{test_user.id}",
        json={"password": "Changed!2026"},
        headers={"Authorization": f"Bearer {admin.json()['access_token']}"},
    )
    assert reset.status_code == 200

    refresh = await _refresh(concurrent_client, _session_headers(victim))
    assert refresh.status_code == 401
    me = await concurrent_client.get("/api/v2/auth/me", headers=access)
    assert me.status_code == 401
    await _login(concurrent_client, password="Changed!2026")


@pytest.mark.asyncio
async def test_failed_update_does_not_end_sessions(
    concurrent_client, test_user, admin_user
):
    """Password and revocation are one transaction with the rest of the edit."""
    victim = await _login(concurrent_client)
    admin = await _login(concurrent_client, "testadmin", "AdminPass123!")

    conflict = await concurrent_client.put(
        f"/api/v2/auth/users/{test_user.id}",
        json={"password": "Changed!2026", "email": admin_user.email},
        headers={"Authorization": f"Bearer {admin.json()['access_token']}"},
    )

    assert conflict.status_code == 409
    refresh = await _refresh(concurrent_client, _session_headers(victim))
    assert refresh.status_code == 200


@pytest.mark.asyncio
async def test_change_password_keeps_only_this_browser(concurrent_client, test_user):
    """The caller gets a new session; every other one ends."""
    here = await _login(concurrent_client)
    elsewhere = await _login(concurrent_client)

    changed = await concurrent_client.post(
        "/api/v2/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "NewPass456!"},
        headers={"Authorization": f"Bearer {here.json()['access_token']}"},
    )
    concurrent_client.cookies.clear()

    assert changed.status_code == 200
    for old in (here, elsewhere):
        me = await concurrent_client.get(
            "/api/v2/auth/me",
            headers={"Authorization": f"Bearer {old.json()['access_token']}"},
        )
        assert me.status_code == 401
        assert (
            await _refresh(concurrent_client, _session_headers(old))
        ).status_code == 401
    assert (
        await _refresh(concurrent_client, _session_headers(changed))
    ).status_code == 200


@pytest.mark.asyncio
async def test_change_password_is_limited_per_account(async_client, auth_headers):
    """A stolen access token must not allow unlimited password guesses."""
    statuses = []
    for i in range(11):
        response = await async_client.post(
            "/api/v2/auth/change-password",
            json={"current_password": f"guess-{i}", "new_password": "NewPass456!"},
            headers={**auth_headers, "X-Real-IP": f"203.0.113.{i}"},
        )
        statuses.append(response.status_code)

    assert statuses == [401] * 10 + [429]
    assert response.headers["Retry-After"] == "900"


def _token_without_version(user) -> dict[str, str]:
    """Mint an access token as releases before session versions did."""
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "exp": now + timedelta(minutes=30),
            "iat": now,
            "sub": user.username,
            "jti": "legacy",
            "type": "access",
            "role": user.role,
            "permissions": [],
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_token_from_before_the_deploy(async_client, test_user, db_session):
    """Old tokens work until the first session bump, never after one."""
    headers = _token_without_version(test_user)
    assert (
        await async_client.get("/api/v2/auth/me", headers=headers)
    ).status_code == 200

    test_user.session_version += 1
    await db_session.commit()

    assert (
        await async_client.get("/api/v2/auth/me", headers=headers)
    ).status_code == 401


@pytest.mark.asyncio
async def test_startup_purges_expired_rows_only(
    concurrent_client, test_user, db_session
):
    """Housekeeping must never delete a session that still works."""
    kept = _session_headers(await _login(concurrent_client))
    now = datetime.now(timezone.utc)
    db_session.add(
        RefreshSession(
            user_id=test_user.id,
            token_jti="expired",
            token_sha256="0" * 64,
            session_version=1,
            expires_at=now - timedelta(seconds=1),
        )
    )
    await db_session.commit()

    await prepare_auth(db_session)

    rows = await db_session.execute(select(RefreshSession.token_jti))
    assert "expired" not in rows.scalars().all()
    assert (await _refresh(concurrent_client, kept)).status_code == 200
