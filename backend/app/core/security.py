"""
Authentication and authorization primitives.

Token model
-----------
* Access token  - type="access",  short-lived, sent as `Authorization: Bearer`.
* Refresh token - type="refresh", long-lived, ONLY accepted by /auth/refresh.
* Both carry `ver` = users.token_version at issue time. Bumping the
  user's token_version (password change/reset, deactivation) invalidates
  every token issued before it.

`get_current_user` decodes an *access* token and then loads the user row
from the database, so deactivation and role changes take effect on the
next request instead of when the token expires.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from supabase import Client

from app.core.config import settings
from app.core.deps import get_supabase
from app.core.exceptions import forbidden, unauthorized
from app.core.logging import get_logger
from app.models.enums import UserRole

logger = get_logger(__name__)

ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# auto_error=False so a missing header yields our 401, not FastAPI's 403.
bearer_scheme = HTTPBearer(auto_error=False)


# ======================================================================
# Passwords
# ======================================================================

def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (ValueError, TypeError):
        # Malformed / unknown hash format stored in the DB.
        logger.warning("auth.password_hash_unverifiable")
        return False


# ======================================================================
# Tokens
# ======================================================================

def _encode(payload: dict) -> str:
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_access_token(
    user_id: str,
    email: str,
    role: str,
    token_version: int = 0,
) -> str:
    now = datetime.now(timezone.utc)
    return _encode(
        {
            "sub": str(user_id),
            "email": email,
            "role": role,
            "ver": int(token_version or 0),
            "iat": now,
            "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
            "type": ACCESS_TOKEN_TYPE,
            "jti": uuid4().hex,
        }
    )


def create_refresh_token(
    user_id: str,
    email: str,
    role: str,
    token_version: int = 0,
) -> str:
    now = datetime.now(timezone.utc)
    return _encode(
        {
            "sub": str(user_id),
            "email": email,
            "role": role,
            "ver": int(token_version or 0),
            "iat": now,
            "exp": now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
            "type": REFRESH_TOKEN_TYPE,
            "jti": uuid4().hex,
        }
    )


def decode_token(token: str, expected_type: str) -> dict:
    """Decode and validate a JWT of the given type, or raise 401."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["exp", "sub", "type"]},
        )
    except jwt.ExpiredSignatureError:
        raise unauthorized("Token has expired.")
    except jwt.InvalidTokenError:
        raise unauthorized("Invalid token.")

    if payload.get("type") != expected_type:
        logger.info("auth.wrong_token_type", extra={"token_type": payload.get("type")})
        raise unauthorized("Invalid token type.")

    return payload


def verify_token(token: str):
    """Backward-compatible helper: returns the access-token payload or None."""
    try:
        return decode_token(token, ACCESS_TOKEN_TYPE)
    except Exception:  # noqa: BLE001 - callers expect None for any invalid token
        return None


# ======================================================================
# Current user
# ======================================================================

def load_active_user(db: Client, user_id: str) -> dict:
    """Fetch the authoritative user row; 401 if missing or inactive."""
    response = (
        db.table("users")
        .select("*")
        .eq("id", user_id)
        .limit(1)
        .execute()
    )
    if not response.data:
        raise unauthorized("User no longer exists.")

    user = response.data[0]
    if not user.get("is_active", False):
        logger.info("auth.inactive_user_rejected", extra={"user_id": user_id})
        raise unauthorized("User account is inactive.")
    return user


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Client = Depends(get_supabase),
) -> dict:
    if credentials is None or not credentials.credentials:
        raise unauthorized("Not authenticated.")

    payload = decode_token(credentials.credentials, ACCESS_TOKEN_TYPE)
    user = load_active_user(db, payload["sub"])

    if int(user.get("token_version") or 0) != int(payload.get("ver") or 0):
        logger.info("auth.revoked_token", extra={"user_id": payload["sub"]})
        raise unauthorized("Session has been revoked. Please sign in again.")

    # "sub" is kept for backward compatibility with existing callers.
    return {
        "sub": str(user["id"]),
        "id": str(user["id"]),
        "email": user["email"],
        "name": user.get("name"),
        "role": user["role"],  # authoritative role from the database
    }


# ======================================================================
# Roles
# ======================================================================

def require_role(*allowed_roles: str | UserRole):
    allowed = {r.value if isinstance(r, UserRole) else r for r in allowed_roles}

    def role_checker(user: dict = Depends(get_current_user)) -> dict:
        if user["role"] not in allowed:
            logger.info(
                "auth.forbidden_role",
                extra={"user_id": user["id"], "role": user["role"]},
            )
            raise forbidden("You do not have permission to perform this action.")
        return user

    return role_checker


ADMIN = UserRole.ADMIN.value
OFFICER = UserRole.OFFICER.value
LCR = UserRole.LCR.value

require_admin = require_role(ADMIN)
require_admin_or_lcr = require_role(ADMIN, LCR)
require_officer = require_role(OFFICER)
require_any_role = require_role(ADMIN, OFFICER, LCR)
