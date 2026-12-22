"""`make db-reset` must only ever drop a local development database."""

import asyncpg
import pytest
from sqlalchemy import make_url

from app.core.config import settings
from scripts.reset_dev_database import recreate_database, refusal_reason

LOCAL = "postgresql+asyncpg://user:pass@localhost:5433/hnf1b_phenopackets"


@pytest.mark.parametrize(
    ("url", "environment"),
    [
        (LOCAL, "production"),
        (LOCAL, "staging"),
        (LOCAL.replace("localhost", "hnf1b_db"), "development"),
        (LOCAL.replace("localhost", "db.example.org"), "development"),
        (LOCAL.replace("hnf1b_phenopackets", "postgres"), "development"),
        (LOCAL.replace("hnf1b_phenopackets", ""), "development"),
    ],
)
def test_refuses_everything_but_a_local_development_database(url, environment):
    assert refusal_reason(make_url(url), environment)


def test_allows_a_local_development_database():
    assert refusal_reason(make_url(LOCAL), "development") is None


async def test_recreates_an_empty_database_despite_open_connections():
    base = make_url(settings.DATABASE_URL)
    url = base.set(database=f"{base.database}_reset")
    await recreate_database(url)  # also covers a database that does not exist

    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    connection = await asyncpg.connect(dsn)
    await connection.execute("CREATE TABLE leftover (id int)")

    await recreate_database(url)

    fresh = await asyncpg.connect(dsn)
    try:
        assert await fresh.fetchval("SELECT to_regclass('leftover')") is None
    finally:
        await fresh.close()
        admin = await asyncpg.connect(
            base.set(drivername="postgresql", database="postgres").render_as_string(
                hide_password=False
            )
        )
        await admin.execute(f'DROP DATABASE "{url.database}" WITH (FORCE)')
        await admin.close()
