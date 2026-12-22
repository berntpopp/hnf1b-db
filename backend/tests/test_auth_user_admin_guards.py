"""User administration: last admin, referenced users, case, input limits."""

import asyncio
import importlib.util
import logging
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select, text

from app.auth.password import get_password_hash
from app.auth.tokens import create_access_token
from app.core.config import settings
from app.models.credential_token import CredentialToken
from app.models.user import User
from app.repositories.user_repository import UserRepository

USERS = "/api/v2/auth/users"
HASH = get_password_hash("Whatever!2026")


def _headers(user: User) -> dict[str, str]:
    """Authorize as a user without logging in through ``async_client``."""
    token = create_access_token(user.username, user.role, user.get_permissions())
    return {"Authorization": f"Bearer {token}"}


async def _add_user(db_session, username, role="viewer", **fields) -> User:
    user = User(
        username=username,
        email=fields.pop("email", f"{username}@example.com"),
        hashed_password=HASH,
        role=role,
        is_active=True,
        **fields,
    )
    db_session.add(user)
    await db_session.commit()
    return user


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"role": "viewer"}, {"is_active": False}])
async def test_last_admin_cannot_be_removed(
    async_client, admin_headers, admin_user, db_session, change
):
    """Nobody could administer the site any more."""
    await _add_user(db_session, "retired", role="admin")
    retired = await UserRepository(db_session).get_by_username("retired")
    retired.is_active = False
    await db_session.commit()

    response = await async_client.put(
        f"{USERS}/{admin_user.id}", json=change, headers=admin_headers
    )

    assert response.status_code == 409
    await db_session.refresh(admin_user)
    assert admin_user.role == "admin" and admin_user.is_active


@pytest.mark.asyncio
async def test_admin_can_step_down_when_another_remains(
    async_client, admin_headers, admin_user, db_session
):
    """The guard protects the last admin only."""
    await _add_user(db_session, "second", role="admin")

    response = await async_client.put(
        f"{USERS}/{admin_user.id}", json={"role": "viewer"}, headers=admin_headers
    )

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_two_admins_cannot_demote_each_other(
    concurrent_client, admin_user, db_session
):
    """Each request alone would be fine; together they would leave no admin."""
    other = await _add_user(db_session, "second", role="admin")
    responses = await asyncio.gather(
        concurrent_client.put(
            f"{USERS}/{other.id}", json={"role": "viewer"}, headers=_headers(admin_user)
        ),
        concurrent_client.put(
            f"{USERS}/{admin_user.id}", json={"role": "viewer"}, headers=_headers(other)
        ),
    )

    # The loser is refused by the guard, or by no longer being an admin.
    statuses = sorted(r.status_code for r in responses)
    assert statuses[0] == 200 and statuses[1] in (403, 409)
    admins = await db_session.execute(
        select(User.id).where(User.role == "admin", User.is_active.is_(True))
    )
    assert len(admins.all()) == 1


@pytest.mark.asyncio
async def test_user_with_comments_cannot_be_deleted(
    async_client, admin_headers, db_session
):
    """The answer names the alternative instead of being a 500."""
    author = await _add_user(db_session, "author")
    await db_session.execute(
        text(
            "INSERT INTO comments (record_type, record_id, author_id, body_markdown)"
            " VALUES ('phenopacket', gen_random_uuid(), :author, 'hello')"
        ),
        {"author": author.id},
    )
    db_session.add(
        CredentialToken(
            user_id=author.id,
            purpose="verify",
            token_sha256="0" * 64,
            email=author.email,
            expires_at=author.created_at,
        )
    )
    await db_session.commit()
    author_id = author.id

    response = await async_client.delete(f"{USERS}/{author_id}", headers=admin_headers)

    assert response.status_code == 409
    assert "Deactivate" in response.json()["detail"]
    kept = await db_session.execute(
        select(CredentialToken.id).where(CredentialToken.user_id == author_id)
    )
    assert len(kept.all()) == 1  # rolled back together with the delete


@pytest.mark.asyncio
async def test_user_with_an_open_draft_cannot_be_deleted(
    async_client, admin_headers, db_session
):
    """Dropping the owner would leave a draft nobody owns, which a CHECK forbids."""
    author = await _add_user(db_session, "drafter", role="curator")
    author_id = author.id
    created = await async_client.post(
        "/api/v2/phenopackets/",
        json={
            "phenopacket": {
                "id": "owned-draft",
                "subject": {"id": "S-1", "sex": "MALE"},
                "phenotypicFeatures": [
                    {"type": {"id": "HP:0000107", "label": "Renal cyst"}}
                ],
                "metaData": {
                    "created": "2026-04-11T00:00:00Z",
                    "createdBy": "test",
                    "phenopacketSchemaVersion": "2.0",
                    "resources": [{"id": "hp", "name": "HPO", "namespacePrefix": "HP"}],
                },
            }
        },
        headers=_headers(author),
    )
    assert created.status_code == 200, created.text

    response = await async_client.delete(f"{USERS}/{author_id}", headers=admin_headers)

    assert response.status_code == 409
    assert "Deactivate" in response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        f"{USERS}?limit=-1",
        f"{USERS}?limit=100000",
        f"{USERS}?skip=-1",
        f"{USERS}/99999999999999999999",
        f"{USERS}/0",
    ],
)
async def test_out_of_range_input_is_rejected(async_client, admin_headers, path):
    """These used to fail in the database driver with a 500."""
    response = await async_client.get(path, headers=admin_headers)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_new_user_gets_a_working_verification_link(
    concurrent_client, admin_user, monkeypatch
):
    """The emailed token must exist in the database once the mail is sent."""
    sent = []
    monkeypatch.setattr(
        "app.api.auth_endpoints.send_email_in_background",
        lambda **mail: sent.append(mail),
    )
    created = await concurrent_client.post(
        USERS,
        json={
            "username": "newcomer",
            "email": "newcomer@example.com",
            "password": "Newcomer!2026",
        },
        headers=_headers(admin_user),
    )
    assert created.status_code == 201

    token = sent[0]["body_html"].split("/verify-email/")[1].split("<")[0]
    verified = await concurrent_client.post(f"/api/v2/auth/verify-email/{token}")

    assert verified.status_code == 200


@pytest.mark.asyncio
async def test_login_and_reset_ignore_case(async_client, test_user, monkeypatch):
    """Names are stored lowercase, and people capitalise their own."""
    sent = []
    monkeypatch.setattr(
        "app.api.auth_endpoints.send_email_in_background",
        lambda **mail: sent.append(mail),
    )

    login = await async_client.post(
        "/api/v2/auth/login",
        json={"username": "TestUser", "password": "TestPass123!"},
    )
    await async_client.post(
        "/api/v2/auth/password-reset/request", json={"email": "TEST@example.com"}
    )

    assert login.status_code == 200
    # To the stored address, not to whatever spelling was submitted.
    assert [mail["to"] for mail in sent] == ["test@example.com"]


@pytest.mark.asyncio
async def test_email_differing_only_in_case_is_taken(
    async_client, admin_headers, test_user
):
    """One mailbox, one account."""
    response = await async_client.post(
        USERS,
        json={
            "username": "copycat",
            "email": "TEST@example.com",
            "password": "Copycat!2026",
        },
        headers=admin_headers,
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_simultaneous_invite_accepts_with_one_username(
    concurrent_client, admin_user, db_session
):
    """The loser gets a 409 and can use the invite again."""
    tokens = []
    for name in ("one", "two"):
        invite = await concurrent_client.post(
            f"{USERS}/invite",
            json={"email": f"{name}@example.com"},
            headers=_headers(admin_user),
        )
        tokens.append(invite.json()["token"])

    responses = await asyncio.gather(
        *(
            concurrent_client.post(
                f"/api/v2/auth/invite/accept/{token}",
                json={"username": "wanted", "password": "Wanted!2026"},
            )
            for token in tokens
        )
    )

    assert sorted(r.status_code for r in responses) == [201, 409]
    used = await db_session.execute(
        select(CredentialToken.id).where(CredentialToken.used_at.is_not(None))
    )
    assert len(used.all()) == 1


# --- migration a4c000000001 -------------------------------------------------


@pytest.fixture
def migration():
    """Load the migration and a connection that is rolled back afterwards."""
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic/versions/a4c000000001_case_insensitive_users.py"
    )
    spec = importlib.util.spec_from_file_location("a4c000000001", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    engine = create_engine(settings.DATABASE_URL.replace("+asyncpg", "+psycopg2"))
    with engine.connect() as connection:
        transaction = connection.begin()
        with Operations.context(MigrationContext.configure(connection)):
            yield module, connection
        transaction.rollback()
    engine.dispose()


def _user_indexes(connection) -> set[str]:
    rows = connection.execute(
        text("SELECT indexname FROM pg_indexes WHERE indexname LIKE 'uq_users_%'")
    )
    return set(rows.scalars())


def test_migration_round_trip(migration):
    """Both indexes go and come back."""
    module, connection = migration
    module.downgrade()
    assert _user_indexes(connection) == set()
    module.upgrade()
    assert _user_indexes(connection) == {
        "uq_users_email_lower",
        "uq_users_username_lower",
    }


def test_migration_survives_case_duplicates(migration, caplog):
    """Existing duplicates are reported by id, not merged, and nothing fails."""
    module, connection = migration
    module.downgrade()
    for username, email in (("dup-a", "Dup@example.com"), ("dup-b", "dup@example.com")):
        connection.execute(
            text(
                "INSERT INTO users (username, email, hashed_password)"
                " VALUES (:username, :email, 'x')"
            ),
            {"username": username, "email": email},
        )

    with caplog.at_level(logging.WARNING):
        module.upgrade()

    assert _user_indexes(connection) == {"uq_users_username_lower"}
    assert "SKIPPED index uq_users_email_lower" in caplog.text
    assert "dup@example.com" not in caplog.text.lower()
    count = connection.execute(
        text("SELECT count(*) FROM users WHERE lower(email) = 'dup@example.com'")
    )
    assert count.scalar() == 2
    module.downgrade()


@pytest.mark.asyncio
async def test_lookup_prefers_the_exact_spelling(db_session):
    """Without the index, legacy duplicates must each reach their own account."""
    await db_session.execute(text("DROP INDEX uq_users_email_lower"))
    for username, email in (("dup-a", "Dup@example.com"), ("dup-b", "dup@example.com")):
        db_session.add(User(username=username, email=email, hashed_password=HASH))
    await db_session.flush()

    repo = UserRepository(db_session)
    assert (await repo.get_by_email("Dup@example.com")).username == "dup-a"
    assert (await repo.get_by_email("dup@example.com")).username == "dup-b"
    assert (await repo.get_by_email("DUP@example.com")).username == "dup-a"
    await db_session.rollback()  # restores the index
