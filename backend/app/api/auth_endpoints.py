"""Authentication API endpoints."""

import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from urllib.parse import urlencode

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy import delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    create_access_token,
    create_refresh_token,
    get_current_user,
    require_admin,
    verify_token,
)
from app.auth.credential_tokens import CredentialTokenService
from app.auth.dependencies import (
    get_best_effort_user,
    require_csrf_token,
    require_session_then_csrf,
)
from app.auth.email import send_email_in_background
from app.auth.password import burn_password_check, check_password, hash_password
from app.auth.permissions import get_all_roles
from app.auth.rate_limit import RateLimiter
from app.auth.session_cookies import clear_auth_cookies, set_auth_cookies
from app.auth.tokens import hash_token
from app.core.config import settings
from app.core.exceptions import build_error_response, http_exception_handler
from app.core.logging_config import mask_email
from app.database import get_db
from app.middleware.rate_limiter import get_client_ip
from app.models.credential_token import CredentialToken
from app.models.refresh_session import RefreshSession
from app.models.user import User
from app.repositories.refresh_session_repository import RefreshSessionRepository
from app.repositories.user_repository import (
    UserConflictError,
    UserEmailConflictError,
    UserReferencedError,
    UserRepository,
)
from app.schemas.auth import (
    InviteAcceptRequest,
    InviteRequest,
    InviteResponse,
    MessageResponse,
    PasswordChange,
    PasswordResetConfirm,
    PasswordResetRequest,
    RoleResponse,
    Token,
    UserCreate,
    UserLogin,
    UserResponse,
    UserUpdateAdmin,
)
from app.utils.audit_logger import log_auth_failure, log_user_action

# users.id is a 32-bit column; larger values would fail in the driver.
MAX_INT32 = 2**31 - 1
UserId = Annotated[int, Path(ge=1, le=MAX_INT32)]


def _assert_user_is_active(user: User) -> None:
    """Reject inactive users before token issuance."""
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive",
        )


def _frontend_base_url() -> str:
    """Return the first CORS origin, stripped, for email link construction.

    Centralizes the helper so every identity-lifecycle email uses the
    same base URL resolution (CORS_ORIGINS can contain spaces after
    commas in env vars — split + strip is not automatic).
    """
    origins = settings.get_cors_origins_list()
    return origins[0] if origins else ""


async def _create_refresh_session_token(
    *,
    user: User,
    refresh_sessions: RefreshSessionRepository,
    rotated_from_jti: str | None = None,
) -> str:
    """Mint a refresh token and persist its server-side session record."""
    refresh_token = create_refresh_token(
        user.username, session_version=user.session_version
    )
    payload = verify_token(refresh_token, token_type="refresh")
    expires_at = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
    await refresh_sessions.create_session(
        user_id=user.id,
        token_jti=payload["jti"],
        token_sha256=hash_token(refresh_token),
        session_version=user.session_version,
        expires_at=expires_at,
        rotated_from_jti=rotated_from_jti,
    )
    return refresh_token


def _csrf_token() -> str:
    """Generate a CSRF token for double-submit cookie validation."""
    return secrets.token_urlsafe(32)


class RefreshRaceError(HTTPException):
    """The refresh token was rotated moments ago by a parallel request.

    Typically two tabs refreshing at once. The winner's cookie is already on
    its way to the browser, so the loser may retry with it.
    """

    def __init__(self) -> None:
        """Build the retryable 401."""
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "refresh_race",
                "message": "Session was just refreshed by another request; retry.",
            },
        )


async def _clear_cookie_error_response(
    request: Request, exc: HTTPException
) -> JSONResponse:
    """Return an auth error response that also clears auth cookies."""
    response = await http_exception_handler(request, exc)
    clear_auth_cookies(response)
    return response


def _was_just_rotated(session: RefreshSession) -> bool:
    """Tell whether a session was revoked within the refresh grace window."""
    if session.revoked_at is None:
        return False
    grace = timedelta(seconds=settings.security.refresh_race_grace_seconds)
    return datetime.now(timezone.utc) - session.revoked_at < grace


async def _resolve_refresh_request(
    request: Request,
    db: AsyncSession,
    *,
    lock_session: bool = False,
) -> tuple[User, RefreshSession, RefreshSessionRepository]:
    """Resolve the user and refresh-session row for a cookie-backed refresh token.

    Raises:
        RefreshRaceError: The token is genuine and was rotated within the
            grace window. Only the direct predecessor of the current token
            qualifies: once that successor is itself rotated or revoked, a
            replay is treated as theft again. No token is ever issued.
        HTTPException: 401 for every other unusable token. If it belongs to a
            known session, the whole token family is revoked.
    """
    refresh_token = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing",
        )

    payload = verify_token(refresh_token, token_type="refresh")
    username = payload.get("sub")
    token_jti = payload.get("jti")
    token_session_version = payload.get("sv")
    if not isinstance(username, str) or not isinstance(token_jti, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    user_repo = UserRepository(db)
    user = await user_repo.get_by_username(username)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )

    refresh_sessions = RefreshSessionRepository(db)
    session = await refresh_sessions.get_by_jti(token_jti, for_update=lock_session)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    token_hash = hash_token(refresh_token)
    token_matches = hmac.compare_digest(session.token_sha256, token_hash)
    token_is_genuine = (
        token_matches
        and session.user_id == user.id
        and session.session_version == user.session_version
        and token_session_version == user.session_version
        and session.expires_at > datetime.now(timezone.utc)
    )
    if token_is_genuine and session.revoked_at is not None:
        if _was_just_rotated(session) and await refresh_sessions.has_active_successor(
            session.token_jti
        ):
            raise RefreshRaceError()

    if not token_is_genuine or session.revoked_at is not None:
        user_id = user.id
        revoked = await refresh_sessions.revoke_family(session.token_jti)
        await db.commit()
        if revoked:
            log_auth_failure(
                reason="REFRESH_TOKEN_REUSED",
                client_ip=get_client_ip(request),
                user_id=user_id,
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    return user, session, refresh_sessions


async def _start_session(user: User, response: Response, db: AsyncSession) -> Token:
    """Commit a new refresh session, set its cookies and mint an access token."""
    refresh_token = await _create_refresh_session_token(
        user=user, refresh_sessions=RefreshSessionRepository(db)
    )
    await db.commit()
    set_auth_cookies(response, refresh_token=refresh_token, csrf_token=_csrf_token())
    return _access_token_for(user)


def _access_token_for(user: User) -> Token:
    """Mint an access token bound to the user's current session version."""
    return Token(
        access_token=create_access_token(
            user.username, user.role, user.get_permissions(), user.session_version
        ),
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


def _login_rejected(
    reason: str, *, client_ip: str, user_id: int | None
) -> HTTPException:
    """Log why a login failed and build the one answer clients get for it."""
    log_auth_failure(reason=reason, client_ip=client_ip, user_id=user_id)
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=(
            "Incorrect username or password. Accounts are locked for "
            f"{settings.ACCOUNT_LOCKOUT_MINUTES} minutes after "
            f"{settings.MAX_LOGIN_ATTEMPTS} failed attempts."
        ),
    )


async def _ensure_active_admin_remains(repo: UserRepository, user: User) -> None:
    """Refuse to demote, deactivate or delete the only active admin."""
    if await repo.lock_active_admin_ids() == {user.id}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This is the only active admin account. Give another user the "
                "admin role first."
            ),
        )


router = APIRouter(prefix="/api/v2/auth", tags=["authentication"])

# Wave 5b Task 9: admin user-management routes live on a sub-router
# with router-level require_admin dependency.  The BFLA matrix in
# test_admin_route_authorization.py asserts every /auth/users/* route
# denies non-admins regardless of per-endpoint guards.
users_router = APIRouter(
    prefix="/users",
    dependencies=[Depends(require_admin)],
    tags=["user-management"],
)


@router.post(
    "/login",
    response_model=Token,
    response_model_exclude_none=True,
    dependencies=[Depends(RateLimiter("login", 10, 60))],
)
async def login(
    credentials: UserLogin,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Token:
    """Login with username and password.

    Returns a short-lived access token and sets refresh/CSRF cookies.

    **Security:**
    - Password verified with Argon2id (or legacy bcrypt via fallback)
    - Legacy bcrypt hashes transparently upgrade to Argon2id on login
    - Account lockout after 5 failed attempts (15 min). A locked account
      answers exactly like a wrong password, whatever password is sent, so a
      lockout neither confirms a guess nor reveals that the account exists.
      Sessions that are already open keep working.
    - Tokens signed with JWT_SECRET

    **Returns:**
    - 200: Login successful with cookie-backed refresh session
    - 401: Invalid credentials or account locked
    - 403: Account inactive
    """
    repo = UserRepository(db)
    client_ip = get_client_ip(request)
    user = await repo.get_by_username(credentials.username)
    # Give the connection back before hashing: logins queued for a hashing
    # worker would otherwise drain the connection pool.
    await db.commit()

    locked = (
        user is not None
        and user.locked_until is not None
        and user.locked_until > datetime.now(timezone.utc)
    )
    if user is None or locked:
        await burn_password_check(credentials.password)
        raise _login_rejected(
            "LOCKED_OUT" if user else "UNKNOWN_USER",
            client_ip=client_ip,
            user_id=user.id if user else None,
        )
    user_id = user.id

    # new_hash is set only when the password was right AND the stored hash is
    # legacy bcrypt that needs upgrading to Argon2id.
    valid, new_hash = await check_password(credentials.password, user.hashed_password)
    if not valid:
        now_locked = await repo.record_failed_login(user)
        raise _login_rejected(
            "ACCOUNT_LOCKED" if now_locked else "BAD_PASSWORD",
            client_ip=client_ip,
            user_id=user_id,
        )

    if not user.is_active:
        log_auth_failure(reason="INACTIVE", client_ip=client_ip, user_id=user_id)
    _assert_user_is_active(user)

    if not await repo.record_successful_login(user):
        await db.rollback()
        raise _login_rejected("LOCKED_OUT", client_ip=client_ip, user_id=user_id)

    # Transparent rehash: no forced logout, no user-visible change.
    if new_hash is not None:
        user.hashed_password = new_hash
        await db.flush()

    token = await _start_session(user, response, db)

    # Log successful login
    log_user_action(
        user_id=user.id,
        action="LOGIN",
        details=f"User '{user.username}' logged in",
    )

    return token


@router.post("/refresh", response_model=Token, response_model_exclude_none=True)
async def refresh_access_token(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Token | JSONResponse:
    """Refresh the access token using the cookie-backed refresh session.

    Implements token rotation for security. The session/CSRF check is
    performed inline (not via Depends) so its HTTPExceptions flow through
    the same ``_clear_cookie_error_response`` handler below and the
    response defensively clears stale auth cookies on every failure
    path — including the anonymous-bootstrap-probe path (#288).

    **Returns:**
    - 200: New access token and rotated auth cookies
    - 401: Anonymous probe (no session cookie) — see #288
    - 401 with code ``refresh_race``: a parallel request has just rotated this
      token. Cookies are left alone; retry once with the new cookie.
    - 403: Session cookie present but CSRF check fails
    """
    try:
        await require_session_then_csrf(request)
        user, session, refresh_sessions = await _resolve_refresh_request(
            request,
            db,
            lock_session=True,
        )
        _assert_user_is_active(user)

        new_refresh_token = await _create_refresh_session_token(
            user=user,
            refresh_sessions=refresh_sessions,
            rotated_from_jti=session.token_jti,
        )
        await refresh_sessions.revoke_session(session)
        await db.commit()
        set_auth_cookies(
            response,
            refresh_token=new_refresh_token,
            csrf_token=_csrf_token(),
        )

        return _access_token_for(user)
    except RefreshRaceError as exc:
        return build_error_response(
            status_code=exc.status_code,
            detail=exc.detail,
            error_code="refresh_race",
            request=request,
        )
    except HTTPException as exc:
        return await _clear_cookie_error_response(request, exc)


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    """Get current authenticated user information.

    **Returns:**
    - 200: User information
    - 401: Not authenticated
    """
    return UserResponse.model_validate(current_user)


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    _: None = Depends(require_csrf_token),
    current_user: User | None = Depends(get_best_effort_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Logout by invalidating refresh token.

    **Returns:**
    - 200: Logout successful
    """
    logout_user = current_user
    refresh_token = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if refresh_token:
        try:
            resolved_user, session, refresh_sessions = await _resolve_refresh_request(
                request,
                db,
                lock_session=True,
            )
            logout_user = logout_user or resolved_user
            await refresh_sessions.revoke_session(session)
        except RefreshRaceError:
            # Another tab has just rotated this token: end that session too,
            # or the user would still be logged in there.
            token_jti = verify_token(refresh_token, token_type="refresh")["jti"]
            await RefreshSessionRepository(db).revoke_family(token_jti)
        except HTTPException:
            # Logout should still clear cookies even if the session is already absent.
            pass

    clear_auth_cookies(response)
    await db.commit()

    if logout_user is not None:
        log_user_action(
            user_id=logout_user.id,
            action="LOGOUT",
            details=f"User '{logout_user.username}' logged out",
        )

    return {"message": "Successfully logged out"}


# Per account, because the attacker to stop here holds a stolen access token.
# The web client repeats a 401 once after refreshing, so a typo counts twice.
_change_password_limit = RateLimiter("change-password", 10, 900)


@router.post("/change-password")
async def change_password(
    password_data: PasswordChange,
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Change current user's password.

    Ends every existing session of the user and starts a new one for the
    caller, so only this browser stays signed in.

    **Returns:**
    - 200: Password changed successfully
    - 401: Current password incorrect
    - 429: Too many attempts for this account
    """
    await _change_password_limit.check(request, f"user:{current_user.id}")
    session_version = current_user.session_version
    await db.commit()  # hand the connection back while hashing

    valid, _ = await check_password(
        password_data.current_password, current_user.hashed_password
    )
    if not valid:
        log_auth_failure(
            reason="BAD_CURRENT_PASSWORD",
            client_ip=get_client_ip(request),
            user_id=current_user.id,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )

    new_hash = await hash_password(password_data.new_password)
    # An admin may have reset the password while this one was being hashed.
    await db.refresh(current_user, with_for_update=True)
    if current_user.session_version != session_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked",
        )
    UserRepository.set_password(current_user, new_hash)
    await RefreshSessionRepository(db).revoke_all_for_user(current_user)
    await _start_session(current_user, response, db)

    log_user_action(
        user_id=current_user.id,
        action="PASSWORD_CHANGE",
        details=f"User '{current_user.username}' changed password",
    )

    return {"message": "Password changed successfully"}


@router.get("/roles", response_model=list[RoleResponse])
async def list_roles(
    current_user: User = Depends(get_current_user),
) -> list[dict[str, str | list[str]]]:
    """List all available roles and their permissions.

    **Returns:**
    - 200: List of role definitions
    """
    return get_all_roles()


# Admin-only endpoints below this line


@users_router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    user_data: UserCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """Create new user (admin only).

    **Security:**
    - Admin access required
    - Password hashed with Argon2id
    - Validates username/email uniqueness

    **Returns:**
    - 201: User created successfully
    - 403: Not admin
    - 409: Username or email already exists
    """
    repo = UserRepository(db)

    # Check uniqueness
    if await repo.get_by_username(user_data.username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{user_data.username}' already exists",
        )

    if await repo.get_by_email(user_data.email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Email '{user_data.email}' already exists",
        )

    try:
        user = await repo.create(user_data)
    except UserConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc

    log_user_action(
        user_id=user.id,
        action="USER_CREATED",
        details=(
            f"Admin '{current_user.username}' created user "
            f"'{user.username}' with role '{user.role}'"
        ),
    )

    # Auto-dispatch email verification (Wave 5c Task 8).
    # Token is committed before email dispatch, or the link would be dead;
    # email errors are logged but do not fail the create-user response.
    token_svc = CredentialTokenService(db)
    raw_token, _ = await token_svc.create_token(
        purpose="verify",
        email=user.email,
        user_id=user.id,
    )
    await db.commit()

    verify_url = f"{_frontend_base_url()}/verify-email/{raw_token}"
    send_email_in_background(
        to=user.email,
        subject=f"Verify your email - {settings.email.from_name}",
        body_html=f"<p>Verify your email: {verify_url}</p>",
        context="create_user.verify_email",
    )

    return UserResponse.model_validate(user)


@users_router.get("", response_model=list[UserResponse])
async def list_users(
    skip: int = Query(0, ge=0, le=MAX_INT32),
    limit: int = Query(100, ge=1, le=1000),
    role: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[UserResponse]:
    """List all users with pagination (admin only).

    **Returns:**
    - 200: List of users
    - 403: Not admin
    """
    repo = UserRepository(db)
    users = await repo.list_users(skip=skip, limit=limit, role=role)

    return [UserResponse.model_validate(user) for user in users]


@users_router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: UserId,
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """Get user by ID (admin only).

    **Returns:**
    - 200: User information
    - 403: Not admin
    - 404: User not found
    """
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {user_id} not found",
        )

    return UserResponse.model_validate(user)


@users_router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: UserId,
    user_data: UserUpdateAdmin,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """Update user (admin only).

    **Returns:**
    - 200: User updated successfully
    - 403: Not admin
    - 404: User not found
    - 409: Email already in use, or this is the only active admin
    """
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {user_id} not found",
        )

    # Wave 5b: block ALL mutations on the _system_migration_ placeholder.
    # This user is the ON DELETE SET NULL fallback for audit-actor FKs —
    # changing its role, deactivating it, or editing its email could
    # break the FK constraint or make audit rows unresolvable.
    if user.username == "_system_migration_":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Cannot modify the _system_migration_ placeholder user — "
                "it is the audit-actor FK fallback from the Wave 5a data "
                "migration and must remain unchanged."
            ),
        )

    deactivates = user_data.is_active is False and user.is_active
    if deactivates or user_data.role not in (None, "admin"):
        await _ensure_active_admin_remains(repo, user)

    try:
        # A new password is how a compromised account is recovered, so it must
        # end the intruder's sessions. repo.update commits both changes at once.
        if deactivates or user_data.password is not None:
            await RefreshSessionRepository(db).revoke_all_for_user(user)
        updated_user = await repo.update(user, user_data)
    except UserEmailConflictError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    changed_fields = ", ".join(sorted(user_data.model_fields_set))
    log_user_action(
        user_id=user_id,
        action="USER_UPDATED",
        details=(
            f"Admin '{current_user.username}' updated user "
            f"'{updated_user.username}' ({changed_fields})"
        ),
    )

    return UserResponse.model_validate(updated_user)


@users_router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UserId,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete user (admin only).

    **Security:**
    - Cannot delete own account (prevents lockout)

    **Returns:**
    - 204: User deleted successfully
    - 403: Not admin
    - 404: User not found
    - 400: Cannot delete own account
    - 409: User has authored content; deactivate the account instead
    """
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {user_id} not found",
        )

    # Wave 5b Task 14: protect the _system_migration_ placeholder user
    if user.username == "_system_migration_":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Cannot delete the _system_migration_ placeholder user — "
                "it is the ON DELETE SET NULL fallback for audit-actor FKs "
                "from the Wave 5a data migration."
            ),
        )

    # Prevent self-deletion
    if user.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete your own account",
        )

    # Two admins deleting each other at the same time would leave none.
    await _ensure_active_admin_remains(repo, user)

    # Wave 5c Task 8: remove credential tokens referencing this user to
    # avoid FK violations (invite/reset/verify tokens are meaningless
    # after the user is deleted). The FK on credential_tokens.user_id
    # does not specify ON DELETE; cleaning up here keeps the deletion
    # atomic without requiring a schema migration.
    await db.execute(
        sa_delete(CredentialToken).where(CredentialToken.user_id == user.id)
    )

    admin_name, username = current_user.username, user.username
    try:
        await repo.delete(user)
    except UserReferencedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"User '{username}' has comments, revisions or review records "
                "and cannot be deleted. Deactivate the account instead."
            ),
        ) from exc

    log_user_action(
        user_id=user_id,
        action="USER_DELETED",
        details=f"Admin '{admin_name}' deleted user '{username}'",
    )


@users_router.patch("/{user_id}/unlock", response_model=UserResponse)
async def unlock_user(
    user_id: UserId,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """Unlock a user account (admin only).

    Wave 5b Task 6: clears ``failed_login_attempts`` and ``locked_until``
    so a user who tripped the 5-failed-attempts / 15-minute lockout can
    log in again without waiting for the window to expire.

    **Returns:**
    - 200: User unlocked successfully
    - 403: Not admin
    - 404: User not found
    """
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {user_id} not found",
        )

    unlocked = await repo.unlock(user)

    log_user_action(
        user_id=user_id,
        action="USER_UNLOCKED",
        details=(f"Admin '{current_user.username}' unlocked user '{user.username}'"),
    )

    return UserResponse.model_validate(unlocked)


@users_router.post(
    "/invite", response_model=InviteResponse, status_code=status.HTTP_201_CREATED
)
async def create_invite(
    invite_data: InviteRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> InviteResponse:
    """Invite a new user by email (admin only).

    Creates a credential token bound to the target email.
    Re-inviting the same email invalidates prior invite tokens.
    """
    token_svc = CredentialTokenService(db)

    try:
        await token_svc.invalidate_by_email_and_purpose(
            email=invite_data.email, purpose="invite"
        )
        raw_token, db_token = await token_svc.create_token(
            purpose="invite",
            email=invite_data.email,
            metadata={"role": invite_data.role},
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # URL-encode email query param — addresses with '+' or reserved
    # characters would otherwise produce broken links (Copilot PR #235).
    accept_url = (
        f"{_frontend_base_url()}/accept-invite/{raw_token}"
        f"?{urlencode({'email': invite_data.email})}"
    )
    send_email_in_background(
        to=invite_data.email,
        subject=f"You've been invited to {settings.email.from_name}",
        body_html=(
            f"<p>You've been invited as a {invite_data.role}. "
            f'Click here to accept: <a href="{accept_url}">{accept_url}</a></p>'
        ),
        context="invite.dispatch",
    )

    log_user_action(
        user_id=current_user.id,
        action="USER_INVITED",
        details=(
            f"Admin '{current_user.username}' invited "
            f"{mask_email(invite_data.email)} as {invite_data.role}"
        ),
    )

    response = InviteResponse(
        email=invite_data.email,
        role=invite_data.role,
        expires_at=db_token.expires_at,
    )

    # Dev-only: include raw token for testing
    if settings.environment == "development":
        response.token = raw_token

    return response


@router.post(
    "/invite/accept/{token}",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RateLimiter("invite-accept", 5, 3600))],
)
async def accept_invite(
    token: str,
    accept_data: InviteAcceptRequest,
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """Accept an invite and create a user account.

    The user is created with is_verified=True (email ownership proved
    by receiving the invite).
    """
    token_svc = CredentialTokenService(db)
    repo = UserRepository(db)

    try:
        db_token = await token_svc.verify_and_consume(token, purpose="invite")

        if db_token is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid, expired, or already-used invite token.",
            )

        if await repo.get_by_username(accept_data.username):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Username '{accept_data.username}' already exists",
            )

        if await repo.get_by_email(db_token.email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Email '{db_token.email}' already exists",
            )

        role = (db_token.metadata_ or {}).get("role", "viewer")
        user = await repo.add(
            User(
                username=accept_data.username,
                email=db_token.email,
                hashed_password=await hash_password(accept_data.password),
                full_name=accept_data.full_name,
                role=role,
                is_active=True,
                is_verified=True,
            )
        )
        await db.commit()
    except UserConflictError as exc:
        # A parallel request took the name after the checks above; the
        # rollback also gives the invite token back.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        raise

    await db.refresh(user)

    log_user_action(
        user_id=user.id,
        action="INVITE_ACCEPTED",
        details=f"User '{user.username}' accepted an invite",
    )

    return UserResponse.model_validate(user)


@router.post(
    "/password-reset/request",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(RateLimiter("reset-request", 3, 3600))],
)
async def request_password_reset(
    reset_data: PasswordResetRequest,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Request a password reset email.

    Always returns 202 regardless of whether the email exists, and does not
    wait for the mail server — see the OWASP Forgot Password Cheat Sheet.
    """
    repo = UserRepository(db)
    user = await repo.get_by_email(reset_data.email)

    raw_token = None
    if user:
        token_svc = CredentialTokenService(db)
        try:
            await token_svc.invalidate_by_email_and_purpose(
                email=user.email, purpose="reset"
            )
            raw_token, _ = await token_svc.create_token(
                purpose="reset",
                email=user.email,
                user_id=user.id,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise

        # To the stored address, never the submitted one: the lookup ignores
        # case, and only the stored spelling is known to be the user's.
        reset_url = f"{_frontend_base_url()}/reset-password/{raw_token}"
        send_email_in_background(
            to=user.email,
            subject=f"Password Reset - {settings.email.from_name}",
            body_html=f"<p>Reset your password: {reset_url}</p>",
            context="password_reset.request",
        )

    response = MessageResponse(
        message="If an account exists with that email, a reset link has been sent."
    )
    if settings.environment == "development" and raw_token:
        response.token = raw_token

    return response


@router.post(
    "/password-reset/confirm/{token}",
    response_model=MessageResponse,
    dependencies=[Depends(RateLimiter("reset-confirm", 5, 3600))],
)
async def confirm_password_reset(
    token: str,
    reset_data: PasswordResetConfirm,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Confirm a password reset with a valid token."""
    token_svc = CredentialTokenService(db)
    repo = UserRepository(db)
    try:
        db_token = await token_svc.verify_and_consume(token, purpose="reset")

        if db_token is None or db_token.user_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid, expired, or already-used reset token.",
            )

        user = await repo.get_by_id(db_token.user_id)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User associated with this token no longer exists.",
            )

        repo.set_password(user, await hash_password(reset_data.new_password))
        await RefreshSessionRepository(db).revoke_all_for_user(user)
        await token_svc.invalidate_by_email_and_purpose(
            email=db_token.email, purpose="reset"
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    log_user_action(
        user_id=user.id,
        action="PASSWORD_RESET",
        details=f"User '{user.username}' reset password via token",
    )

    return MessageResponse(message="Password reset successful.")


@router.post(
    "/verify-email/resend",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(RateLimiter("verify-resend", 3, 3600))],
)
async def resend_verification(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Resend email verification (authenticated, unverified users only)."""
    if current_user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is already verified.",
        )

    token_svc = CredentialTokenService(db)
    try:
        await token_svc.invalidate_by_email_and_purpose(
            email=current_user.email, purpose="verify"
        )
        raw_token, _ = await token_svc.create_token(
            purpose="verify",
            email=current_user.email,
            user_id=current_user.id,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    verify_url = f"{_frontend_base_url()}/verify-email/{raw_token}"
    send_email_in_background(
        to=current_user.email,
        subject=f"Verify your email - {settings.email.from_name}",
        body_html=f"<p>Verify your email: {verify_url}</p>",
        context="verify_email.resend",
    )

    response = MessageResponse(message="Verification email sent.")
    if settings.environment == "development":
        response.token = raw_token
    return response


@router.post(
    "/verify-email/{token}",
    response_model=MessageResponse,
    dependencies=[Depends(RateLimiter("verify-email", 5, 3600))],
)
async def verify_email(
    token: str,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Verify email address using a credential token."""
    token_svc = CredentialTokenService(db)
    repo = UserRepository(db)
    try:
        db_token = await token_svc.verify_and_consume(token, purpose="verify")

        if db_token is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid, expired, or already-used verification token.",
            )

        if db_token.user_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Verification token is not bound to a user.",
            )

        user = await repo.get_by_id(db_token.user_id)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User associated with this token no longer exists.",
            )

        user.is_verified = True
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    log_user_action(
        user_id=user.id,
        action="EMAIL_VERIFIED",
        details=f"User '{user.username}' verified their email",
    )

    return MessageResponse(message="Email verified successfully.")


# Wave 5b Task 9: mount the admin user-management sub-router
router.include_router(users_router)
