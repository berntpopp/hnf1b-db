"""Drop and recreate the empty local development database.

``alembic downgrade base`` cannot do this: some migrations refuse to downgrade
on purpose. Refuses anything but a local database with ENVIRONMENT=development,
and asks for the database name unless ``--yes`` is given.

Usage: ``make db-reset`` (also applies the migrations afterwards).
"""

import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

import asyncpg
from sqlalchemy.engine import URL, make_url

from app.core.config import settings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
SYSTEM_DATABASES = {"postgres", "template0", "template1"}


def refusal_reason(url: URL, environment: str) -> str | None:
    """Return why this database must not be dropped, or None if it may be."""
    if environment != "development":
        return f"ENVIRONMENT is {environment!r}, not 'development'"
    if url.host not in LOCAL_HOSTS:
        return f"the database host {url.host!r} is not this machine"
    if not url.database or url.database in SYSTEM_DATABASES:
        return f"{url.database!r} is not an application database"
    return None


async def recreate_database(url: URL) -> None:
    """Drop the database, closing its open connections, and create it again."""
    connection = await asyncpg.connect(
        host=url.host,
        port=url.port or 5432,
        user=url.username,
        password=url.password,
        database="postgres",
    )
    try:
        name = '"' + str(url.database).replace('"', '""') + '"'
        await connection.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await connection.execute(f"CREATE DATABASE {name}")
    finally:
        await connection.close()


def main() -> int:
    """Check, confirm and reset. Return the process exit code."""
    url = make_url(settings.DATABASE_URL)
    reason = refusal_reason(url, settings.environment)
    if reason:
        print(f"Refusing to reset the database: {reason}.", file=sys.stderr)
        return 1
    if "--yes" not in sys.argv[1:]:
        print(f"This DELETES all data in {url.database} on {url.host}:{url.port}.")
        try:
            answer = input("Type the database name to continue: ")
        except EOFError:
            answer = ""
        if answer.strip() != url.database:
            print("Aborted; nothing was changed.", file=sys.stderr)
            return 1
    asyncio.run(recreate_database(url))
    print(f"Recreated empty database {url.database}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
