"""Repository helpers for refresh-session persistence."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.refresh_session import RefreshSession
from app.models.user import User


class RefreshSessionRepository:
    """Repository for refresh-session persistence and invalidation primitives."""

    def __init__(self, db: AsyncSession):
        """Initialize the repository with an async database session."""
        self.db = db

    @staticmethod
    def _maybe_lock(
        statement: Select[tuple[RefreshSession]], *, for_update: bool
    ) -> Select[tuple[RefreshSession]]:
        """Apply row locking when the caller needs transaction isolation."""
        return statement.with_for_update() if for_update else statement

    async def create_session(
        self,
        *,
        user_id: int,
        token_jti: str,
        token_sha256: str,
        session_version: int,
        expires_at: datetime,
        rotated_from_jti: str | None = None,
    ) -> RefreshSession:
        """Persist a new refresh session."""
        session = RefreshSession(
            user_id=user_id,
            token_jti=token_jti,
            token_sha256=token_sha256,
            session_version=session_version,
            expires_at=expires_at,
            rotated_from_jti=rotated_from_jti,
        )
        self.db.add(session)
        await self.db.flush()
        return session

    async def get_by_jti(
        self, token_jti: str, *, for_update: bool = False
    ) -> RefreshSession | None:
        """Fetch a refresh session by JWT ID."""
        statement = self._maybe_lock(
            select(RefreshSession).where(RefreshSession.token_jti == token_jti),
            for_update=for_update,
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def has_active_successor(self, token_jti: str) -> bool:
        """Tell whether a token was rotated into one that is still current."""
        result = await self.db.execute(
            select(RefreshSession.id)
            .where(
                RefreshSession.rotated_from_jti == token_jti,
                RefreshSession.revoked_at.is_(None),
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def revoke_session(self, session: RefreshSession) -> RefreshSession:
        """Mark one refresh session as revoked."""
        if session.revoked_at is None:
            session.revoked_at = datetime.now(timezone.utc)
            await self.db.flush()
        return session

    async def revoke_family(self, token_jti: str) -> int:
        """Revoke a refresh-session rotation chain starting from one JTI."""
        root = await self.get_by_jti(token_jti)
        if root is None:
            return 0

        pending = [root.token_jti]
        seen_jtis: set[str] = set()
        sessions_by_jti: dict[str, RefreshSession] = {}

        while pending:
            current_jti = pending.pop()
            if current_jti in seen_jtis:
                continue
            seen_jtis.add(current_jti)
            result = await self.db.execute(
                select(RefreshSession).where(
                    (RefreshSession.token_jti == current_jti)
                    | (RefreshSession.rotated_from_jti == current_jti)
                )
            )
            for session in result.scalars().all():
                sessions_by_jti.setdefault(session.token_jti, session)
                if session.token_jti != current_jti:
                    pending.append(session.token_jti)

        revoked_at = datetime.now(timezone.utc)
        changed = 0
        for session in sessions_by_jti.values():
            if session.revoked_at is None:
                session.revoked_at = revoked_at
                changed += 1

        await self.db.commit()
        return changed

    async def revoke_all_for_user(self, user: User) -> int:
        """Revoke every session of a user, without committing.

        Bumping ``session_version`` also invalidates access tokens that are
        already in circulation. The caller commits this together with the
        change that made it necessary, so neither can land alone.

        Returns:
            Number of refresh sessions revoked
        """
        user.session_version = User.session_version + 1
        await self.db.flush()
        await self.db.refresh(user, ["session_version"])

        result = await self.db.execute(
            select(RefreshSession).where(
                RefreshSession.user_id == user.id,
                RefreshSession.revoked_at.is_(None),
            )
        )
        sessions = list(result.scalars().all())
        revoked_at = datetime.now(timezone.utc)
        for session in sessions:
            session.revoked_at = revoked_at
        await self.db.flush()
        return len(sessions)
