"""Create the initial admin user, or reset it on explicit request.

Runs on every container start, so by default it only creates a missing
account: it must never undo a password change, demotion or deactivation. To
recover a lost admin login, run it by hand with ``--reset``.
"""

import argparse
import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.password import get_password_hash
from app.core.config import settings
from app.models.user import User
from app.repositories.refresh_session_repository import RefreshSessionRepository
from app.repositories.user_repository import UserRepository


async def create_admin_user(reset: bool = False) -> None:
    """Create the admin from environment settings if it does not exist.

    Args:
        reset: Give an existing account the configured password and the admin
            role again, unlock and reactivate it, and end its sessions.
    """
    username = settings.ADMIN_USERNAME

    engine = create_async_engine(
        settings.DATABASE_URL, echo=False, hide_parameters=True
    )
    async_session_maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    try:
        async with async_session_maker() as db:
            users = UserRepository(db)
            existing = await users.get_by_username(username)

            if existing and not reset:
                print(f"Admin user '{username}' already exists; left unchanged.")
                return

            if existing:
                users.set_password(existing, get_password_hash(settings.ADMIN_PASSWORD))
                existing.role = "admin"
                existing.is_active = True
                existing.is_verified = True
                await RefreshSessionRepository(db).revoke_all_for_user(existing)
                await db.commit()
                print(f"✅ Admin user '{username}' reset from $ADMIN_PASSWORD.")
                return

            # Never adopt the account that owns the address: it is somebody
            # else's, and would silently become an admin.
            if await users.get_by_email(settings.ADMIN_EMAIL):
                print(
                    f"❌ Admin user '{username}' not created: another account "
                    "already uses $ADMIN_EMAIL."
                )
                sys.exit(1)

            db.add(
                User(
                    email=settings.ADMIN_EMAIL,
                    username=username,
                    hashed_password=get_password_hash(settings.ADMIN_PASSWORD),
                    full_name="Administrator",
                    role="admin",
                    is_active=True,
                    is_verified=True,
                )
            )
            try:
                await db.commit()
            except IntegrityError:
                # Another container starting at the same time was faster.
                await db.rollback()
                print(f"Admin user '{username}' was created concurrently.")
                return
            print(f"✅ Admin user '{username}' created with $ADMIN_PASSWORD.")
            print("⚠️  Change this password after the first login.")
    except Exception as e:
        # The message of a database error can contain the statement's values.
        print(f"❌ Error creating admin user: {type(e).__name__}")
        sys.exit(1)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reset",
        action="store_true",
        help="overwrite the existing admin's password, role and status",
    )
    asyncio.run(create_admin_user(reset=parser.parse_args().reset))
