"""JWT token creation and verification."""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, status

from app.core.config import settings

# Tokens minted before access tokens carried ``sv`` are read as this version,
# the lowest a user can have: they keep working until they expire, and any
# session bump (password change or reset, deactivation) invalidates them.
LEGACY_SESSION_VERSION = 1


def hash_token(token: str) -> str:
    """Return the SHA-256 hex digest under which token material is stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(
    subject: str,
    role: str,
    permissions: list[str],
    session_version: int = LEGACY_SESSION_VERSION,
) -> str:
    """Create JWT access token.

    Args:
        subject: Username (JWT sub claim)
        role: User role
        permissions: List of permission strings
        session_version: Current per-user session version; a later bump
            invalidates the token before it expires

    Returns:
        Encoded JWT token string
    """
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )

    payload = {
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "sub": subject,
        "jti": str(uuid.uuid4()),  # Unique token ID (RFC 7519)
        "type": "access",
        "role": role,
        "permissions": permissions,
        "sv": session_version,
    }

    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(
    subject: str, session_version: int = LEGACY_SESSION_VERSION
) -> str:
    """Create JWT refresh token.

    Args:
        subject: Username (JWT sub claim)
        session_version: Current per-user refresh session version

    Returns:
        Encoded JWT refresh token string
    """
    expire = datetime.now(timezone.utc) + timedelta(
        days=settings.REFRESH_TOKEN_EXPIRE_DAYS
    )

    payload = {
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "sub": subject,
        "jti": str(uuid.uuid4()),  # Unique token ID (RFC 7519) ensures rotation
        "type": "refresh",
        "sv": session_version,
    }

    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def verify_token(token: str, token_type: str = "access") -> dict:
    """Verify and decode JWT token.

    Args:
        token: JWT token string
        token_type: Expected token type ("access" or "refresh")

    Returns:
        Decoded token payload

    Raises:
        HTTPException: 401 if token is invalid or expired
    """
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM]
        )

        if payload.get("type") != token_type:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid token type, expected {token_type}",
                headers={"WWW-Authenticate": "Bearer"},
            )

        return payload

    except jwt.ExpiredSignatureError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        ) from e

    except jwt.InvalidTokenError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from e
