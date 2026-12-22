"""VarN numbers are permanent, unique and assigned without writing on reads."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from app.core.cache import cache
from app.core.config import settings
from tests.analytics_seed import publish, record, variant

PATH = "/api/v2/phenopackets/aggregate/all-variants"
MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic/versions/a2c0d1e2f301_persist_variant_public_numbers.py"
)


@pytest_asyncio.fixture
async def numbers(async_client):
    """Return a function giving ``{variant_id: "VarN"}`` as anonymous users see it."""

    async def read(**params) -> dict[str, str]:
        cache.clear_fallback()  # the endpoint allows five requests per second
        response = await async_client.get(PATH, params=params)
        assert response.status_code == 200, response.text
        return {r["variant_id"]: r["simple_id"] for r in response.json()["data"]}

    return read


@pytest.mark.asyncio
async def test_numbers_survive_new_carriers_and_deletions(
    db_session, admin_user, numbers
):
    """A variant that becomes more frequent, or disappears, renames nothing."""
    await publish(db_session, admin_user, [record(variant("c.100A>G"))], "first")
    await publish(db_session, admin_user, [record(variant("c.200A>G"))], "second")
    before = await numbers()
    assert before == {"var:HNF1B:c.100A>G": "Var1", "var:HNF1B:c.200A>G": "Var2"}

    # c.200 is now the most frequent variant; ranking would make it Var1.
    await publish(
        db_session, admin_user, [record(variant("c.200A>G")) for _ in range(3)], "more"
    )
    assert await numbers() == before

    # Var1 disappears; its number is not given to the next new variant.
    await db_session.execute(
        text(
            "UPDATE phenopackets SET deleted_at = now() WHERE phenopacket_id = 'first-0'"
        )
    )
    await db_session.commit()
    await publish(db_session, admin_user, [record(variant("c.300A>G"))], "third")
    assert await numbers() == {
        "var:HNF1B:c.200A>G": "Var2",
        "var:HNF1B:c.300A>G": "Var3",
    }


@pytest.mark.asyncio
async def test_search_by_number_is_exact(db_session, admin_user, numbers):
    """Var1 finds Var1, not Var10 to Var12; text search still works."""
    await publish(
        db_session, admin_user, [record(variant(f"c.{i}A>G")) for i in range(100, 112)]
    )
    everything = await numbers()
    assert len(set(everything.values())) == 12
    for query in ("Var1", "var1", "VAR1"):
        assert list((await numbers(query=query)).values()) == ["Var1"]
    assert await numbers(query="Var99") == {}
    # A descriptor id starts with "var:" too.
    assert list(await numbers(query="var:HNF1B:c.105")) == ["var:HNF1B:c.105A>G"]


@pytest.mark.asyncio
async def test_unnumbered_variants_get_a_stable_fallback(
    db_session, admin_user, numbers
):
    """Rows written around the trigger are still listed, without a collision."""
    # One commit each: within a commit the order of assignment is not defined.
    for i in (100, 200, 300):
        await publish(db_session, admin_user, [record(variant(f"c.{i}A>G"))], f"n{i}")
    await db_session.execute(
        text("DELETE FROM variant_public_numbers WHERE variant_number <> 2")
    )
    await db_session.commit()
    expected = {
        "var:HNF1B:c.100A>G": "Var3",
        "var:HNF1B:c.200A>G": "Var2",
        "var:HNF1B:c.300A>G": "Var4",
    }
    assert await numbers() == expected
    assert await numbers(query="c.300") == {"var:HNF1B:c.300A>G": "Var4"}
    stored = await db_session.execute(
        text("SELECT count(*) FROM variant_public_numbers")
    )
    assert stored.scalar_one() == 1, "reading must not write"


@pytest.mark.asyncio
async def test_concurrent_publication_of_one_variant(db_session, admin_user, numbers):
    """Simultaneous commits agree on one number and neither fails."""
    from app.database import async_session_maker

    async def publish_one(index: int) -> None:
        async with async_session_maker() as session:
            await publish(
                session,
                admin_user,
                [record(variant("c.100A>G"), variant(f"c.{200 + index}A>G"))],
                f"parallel{index}",
            )

    await asyncio.gather(*(publish_one(i) for i in range(6)))
    assigned = await numbers()
    assert len(assigned) == 7
    assert len(set(assigned.values())) == 7


@pytest.mark.asyncio
async def test_malformed_and_synthetic_records_get_no_number(db_session, admin_user):
    """Odd shapes must not block publishing, e2e- fixtures not use up numbers."""
    await publish(
        db_session,
        admin_user,
        [
            {"interpretations": [None, {"diagnosis": {}}, {"diagnosis": 3}]},
            {},
        ],
    )
    await publish(db_session, admin_user, [record(variant("c.100A>G"))], "e2e-num")
    stored = await db_session.execute(
        text("SELECT count(*) FROM variant_public_numbers")
    )
    assert stored.scalar_one() == 0


@pytest.mark.asyncio
async def test_migration_keeps_the_numbers_shown_before(db_session, admin_user):
    """Seeding uses the former ranking, and the next new variant continues it."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant("c.300A>G")),
            record(variant("c.200A>G")),
            record(variant("c.200A>G")),
            record(variant("c.100A>G")),
        ],
    )
    spec = importlib.util.spec_from_file_location("var_numbers", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    engine = create_engine(
        settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    )
    try:
        with engine.connect() as conn, conn.begin() as transaction:
            with Operations.context(MigrationContext.configure(conn)):
                module.downgrade()
                module.upgrade()
            seeded = dict(
                conn.execute(
                    text(
                        "SELECT variant_id, variant_number FROM variant_public_numbers"
                    )
                ).all()
            )
            upcoming = conn.execute(
                text(
                    "INSERT INTO variant_public_numbers (variant_id) VALUES ('new') "
                    "RETURNING variant_number"
                )
            ).scalar_one()
            transaction.rollback()
    finally:
        engine.dispose()
    assert seeded == {
        "var:HNF1B:c.200A>G": 1,
        "var:HNF1B:c.100A>G": 2,
        "var:HNF1B:c.300A>G": 3,
    }
    assert upcoming == 4
