"""The bootstrap script runs on every container start."""

import pytest
from sqlalchemy import select

import scripts.create_admin_user as admin_script
from app.auth.password import get_password_hash, verify_password
from app.models.user import User

SECRET = "configured-password-9000"


@pytest.fixture(autouse=True)
def _admin_settings(monkeypatch):
    """Configure the bootstrap account."""
    monkeypatch.setattr(admin_script.settings, "ADMIN_USERNAME", "boss")
    monkeypatch.setattr(admin_script.settings, "ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setattr(admin_script.settings, "ADMIN_PASSWORD", SECRET)


async def _user(db_session, username="boss") -> User | None:
    result = await db_session.execute(
        select(User)
        .where(User.username == username)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _add(db_session, **fields) -> User:
    defaults = {
        "username": "boss",
        "email": "boss@example.com",
        "hashed_password": get_password_hash("Rotated!2026"),
        "role": "viewer",
        "is_active": False,
    }
    user = User(**(defaults | fields))
    db_session.add(user)
    await db_session.commit()
    return user


@pytest.mark.asyncio
async def test_creates_missing_admin_without_printing_the_password(db_session, capsys):
    """Container logs are not a place for credentials."""
    await admin_script.create_admin_user()

    admin = await _user(db_session)
    assert admin.role == "admin" and admin.is_active
    assert verify_password(SECRET, admin.hashed_password)
    assert SECRET not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_restart_leaves_the_account_alone(db_session, capsys):
    """A rotated password, demotion or deactivation must survive a restart."""
    await _add(db_session, failed_login_attempts=3)

    await admin_script.create_admin_user()

    admin = await _user(db_session)
    assert (admin.role, admin.is_active) == ("viewer", False)
    assert admin.failed_login_attempts == 3
    assert verify_password("Rotated!2026", admin.hashed_password)
    assert SECRET not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_explicit_reset_recovers_the_account(db_session, capsys):
    """--reset restores access and ends whatever sessions existed."""
    before = (await _add(db_session, failed_login_attempts=5)).session_version

    await admin_script.create_admin_user(reset=True)

    admin = await _user(db_session)
    assert (admin.role, admin.is_active) == ("admin", True)
    assert admin.failed_login_attempts == 0
    assert admin.session_version == before + 1
    assert verify_password(SECRET, admin.hashed_password)
    assert SECRET not in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize("reset", [False, True])
async def test_never_promotes_the_owner_of_the_address(db_session, reset):
    """Somebody else's account must not become an admin by sharing an email."""
    await _add(db_session, username="curie", email="Boss@example.com", is_active=True)

    with pytest.raises(SystemExit) as exit_info:
        await admin_script.create_admin_user(reset=reset)

    assert exit_info.value.code == 1
    assert (await _user(db_session, "curie")).role == "viewer"
    assert await _user(db_session) is None
