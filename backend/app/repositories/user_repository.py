"""User repository for database operations."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import ColumnElement, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password import hash_password
from app.core.config import settings
from app.models.user import User
from app.schemas.auth import UserCreate, UserUpdateAdmin, UserUpdatePublic


class UserConflictError(Exception):
    """Raised when a write would violate a unique username or email."""


class UserEmailConflictError(UserConflictError):
    """Raised when an update would violate the unique email constraint."""


class UserReferencedError(Exception):
    """Raised when a user cannot be deleted because other records point to it."""


def _duplicate_email_message(email: str) -> str:
    """Return the canonical duplicate-email conflict message."""
    return f"Email '{email}' already exists"


def _sqlstate(exc: IntegrityError) -> str | None:
    """Return the PostgreSQL error code behind an ``IntegrityError``."""
    return getattr(exc.orig, "sqlstate", None)


def _conflict_from(
    exc: IntegrityError, *, username: str, email: str
) -> UserConflictError | None:
    """Translate a unique violation on ``users``; ``None`` for anything else."""
    if _sqlstate(exc) != "23505":
        return None
    if "username" in str(exc.orig):
        return UserConflictError(f"Username '{username}' already exists")
    return UserEmailConflictError(_duplicate_email_message(email))


class UserRepository:
    """Repository for user CRUD operations."""

    def __init__(self, db: AsyncSession):
        """Initialize repository with database session.

        Args:
            db: Async SQLAlchemy session
        """
        self.db = db

    async def get_by_id(self, user_id: int) -> User | None:
        """Get user by ID.

        Args:
            user_id: User ID

        Returns:
            User instance or None if not found
        """
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_by_username(self, username: str) -> User | None:
        """Get user by username, ignoring case.

        An exact match wins, which keeps the lookup deterministic for accounts
        created before case-insensitive uniqueness was enforced.

        Args:
            username: Username

        Returns:
            User instance or None if not found
        """
        result = await self.db.execute(
            select(User)
            .where(func.lower(User.username) == func.lower(username))
            .order_by((User.username == username).desc(), User.id)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Get user by email, ignoring case (an exact match wins).

        Args:
            email: Email address

        Returns:
            User instance or None if not found
        """
        result = await self.db.execute(
            select(User)
            .where(func.lower(User.email) == func.lower(email))
            .order_by((User.email == email).desc(), User.id)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def add(self, user: User) -> User:
        """Insert a user without committing the enclosing transaction.

        Raises:
            UserConflictError: If the username or email is already taken,
                including by a concurrent request.
        """
        self.db.add(user)
        try:
            await self.db.flush()
        except IntegrityError as exc:
            conflict = _conflict_from(exc, username=user.username, email=user.email)
            await self.db.rollback()
            if conflict is not None:
                raise conflict from exc
            raise
        return user

    async def create(self, user_data: UserCreate) -> User:
        """Create new user.

        Args:
            user_data: User creation data

        Returns:
            Created user instance

        Raises:
            UserConflictError: If the username or email is already taken.
        """
        user = await self.add(
            User(
                username=user_data.username,
                email=user_data.email,
                hashed_password=await hash_password(user_data.password),
                full_name=user_data.full_name,
                role=user_data.role,
                is_active=True,
                is_verified=False,
            )
        )
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def update(
        self, user: User, user_data: UserUpdateAdmin | UserUpdatePublic
    ) -> User:
        """Update user fields.

        Accepts either UserUpdateAdmin or UserUpdatePublic. Wave 5b Task 7:
        the repo reads role/is_active via getattr so a UserUpdatePublic
        instance simply doesn't update those fields (BOPLA-safe by
        construction — the attributes don't exist on the schema).

        Args:
            user: User instance to update
            user_data: Update data (admin or public schema)

        Returns:
            Updated user instance
        """
        if user_data.email is not None:
            existing_user = await self.get_by_email(user_data.email)
            if existing_user is not None and existing_user.id != user.id:
                raise UserEmailConflictError(_duplicate_email_message(user_data.email))

        # Update only provided fields
        if user_data.email is not None:
            user.email = user_data.email

        if user_data.password is not None:
            self.set_password(user, await hash_password(user_data.password))

        if user_data.full_name is not None:
            user.full_name = user_data.full_name

        # Admin-only fields — read via getattr so UserUpdatePublic is safe
        role = getattr(user_data, "role", None)
        if role is not None:
            user.role = role

        is_active = getattr(user_data, "is_active", None)
        if is_active is not None:
            user.is_active = is_active

        user.updated_at = datetime.now(timezone.utc)

        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            if user_data.email is not None and _sqlstate(exc) == "23505":
                raise UserEmailConflictError(
                    _duplicate_email_message(user_data.email)
                ) from exc
            raise
        await self.db.refresh(user)
        return user

    async def delete(self, user: User) -> None:
        """Delete user.

        Args:
            user: User instance to delete

        Raises:
            UserReferencedError: If comments, revisions, review events or an
                open draft still reference the user.
        """
        await self.db.delete(user)
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            # foreign_key_violation / restrict_violation / check_violation: an open
            # draft must keep its owner (ck_phenopackets_active_edit_owner).
            if _sqlstate(exc) in {"23503", "23001", "23514"}:
                raise UserReferencedError from exc
            raise

    async def lock_active_admin_ids(self) -> set[int]:
        """Lock the active admin rows and return their ids.

        The row locks serialise requests that would each remove a different
        admin, so together they cannot remove the last one.
        """
        result = await self.db.execute(
            select(User.id)
            .where(User.role == "admin", User.is_active.is_(True))
            .order_by(User.id)
            .with_for_update()
        )
        return set(result.scalars().all())

    async def list_users(
        self, skip: int = 0, limit: int = 100, role: str | None = None
    ) -> list[User]:
        """List users with pagination and optional filtering.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records to return
            role: Optional role filter

        Returns:
            List of user instances
        """
        query = select(User).offset(skip).limit(limit).order_by(User.created_at.desc())

        if role:
            query = query.where(User.role == role)

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def record_failed_login(self, user: User) -> bool:
        """Count a failed login and lock the account when the limit is reached.

        A single UPDATE, so parallel guesses cannot overwrite each other's
        count. An expired lock restarts the count, and an active lock is left
        alone: guessing during a lockout must not extend it.

        Args:
            user: User instance

        Returns:
            True when this failure locked the account
        """
        now = datetime.now(timezone.utc)
        attempts = case(
            (User.locked_until.is_not(None), 1),
            else_=User.failed_login_attempts + 1,
        )
        result = await self.db.execute(
            update(User)
            .where(User.id == user.id, self._not_locked(now))
            .values(
                failed_login_attempts=attempts,
                locked_until=case(
                    (
                        attempts >= settings.MAX_LOGIN_ATTEMPTS,
                        now + timedelta(minutes=settings.ACCOUNT_LOCKOUT_MINUTES),
                    ),
                    else_=None,
                ),
            )
            .returning(User.locked_until)
            .execution_options(synchronize_session=False)
        )
        row = result.one_or_none()
        await self.db.commit()
        await self.db.refresh(user)
        return row is not None and row.locked_until is not None

    async def record_successful_login(self, user: User) -> bool:
        """Reset the failure count, unless the account changed meanwhile.

        Args:
            user: User instance as loaded before its password was checked

        Returns:
            False when, during the check, parallel failures locked the account
            or an admin deactivated it or reset its password; the login must
            then be refused.
        """
        now = datetime.now(timezone.utc)
        result = await self.db.execute(
            update(User)
            .where(
                User.id == user.id,
                User.is_active.is_(True),
                User.hashed_password == user.hashed_password,
                self._not_locked(now),
            )
            .values(last_login=now, failed_login_attempts=0, locked_until=None)
            .returning(User.id)
            .execution_options(synchronize_session=False)
        )
        if result.one_or_none() is None:
            return False
        await self.db.refresh(user)
        return True

    @staticmethod
    def _not_locked(now: datetime) -> ColumnElement[bool]:
        """Match rows without an active login lockout."""
        return or_(User.locked_until.is_(None), User.locked_until <= now)

    @staticmethod
    def set_password(user: User, hashed_password: str) -> None:
        """Store a new password hash and lift any login lockout."""
        user.hashed_password = hashed_password
        user.failed_login_attempts = 0
        user.locked_until = None

    async def unlock(self, user: User) -> User:
        """Clear failed login attempts and lockout for a user.

        Wave 5b Task 6: called by the admin PATCH /auth/users/{id}/unlock
        endpoint to rescue a user who tripped the lockout (5 failed
        attempts → 15-minute lock per settings.MAX_LOGIN_ATTEMPTS /
        ACCOUNT_LOCKOUT_MINUTES).

        Args:
            user: User instance to unlock

        Returns:
            The refreshed user instance with counters cleared.
        """
        user.failed_login_attempts = 0
        user.locked_until = None
        await self.db.commit()
        await self.db.refresh(user)
        return user
