"""Startup work for the auth subsystem."""

import logging
from datetime import datetime, timezone

from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password import burn_password_check
from app.models.credential_token import CredentialToken
from app.models.refresh_session import RefreshSession

logger = logging.getLogger(__name__)


async def prepare_auth(db: AsyncSession) -> None:
    """Warm up password checking and drop expired session and token rows.

    Expired tokens are rejected before their row is looked up, so the rows
    serve no purpose any more; nothing else ever deleted them.

    Args:
        db: Database session
    """
    # Computes the dummy hash now, so the first unknown login is not slower.
    await burn_password_check("warm-up")

    now = datetime.now(timezone.utc)
    try:
        await db.execute(delete(RefreshSession).where(RefreshSession.expires_at < now))
        await db.execute(
            delete(CredentialToken).where(CredentialToken.expires_at < now)
        )
        await db.commit()
    except SQLAlchemyError:
        # Housekeeping only; it must not keep the API from starting.
        await db.rollback()
        logger.warning("Could not purge expired auth rows", exc_info=True)
