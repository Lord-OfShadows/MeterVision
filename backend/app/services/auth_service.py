"""
app/services/auth_service.py

Login, token refresh, registration, profile and password management.

Session revocation: users.token_version is embedded in every JWT. Password
change, password reset and deactivation increment it, which invalidates
all access AND refresh tokens issued earlier (see app.core.security).
Logout is client-side (tokens are deleted on the device); it does not bump
token_version because that would also sign the user out on every other
device.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from supabase import Client

from app.core.config import settings
from app.core.exceptions import bad_request, conflict, not_found, unauthorized
from app.core.logging import get_logger
from app.core.security import (
    REFRESH_TOKEN_TYPE,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.auth import (
    ChangePasswordRequest,
    LoginData,
    LoginRequest,
    RefreshSessionData,
    RefreshSessionRequest,
    RegisterUserData,
    RegisterUserRequest,
    ResetPasswordRequest,
    UpdateProfileRequest,
    UserProfile,
)
from app.models.enums import UserRole
from app.services.audit_service import AuditService
from app.services.email_service import EmailNotConfigured, EmailService

logger = get_logger(__name__)

# Generic message so failed logins never reveal whether an e-mail exists.
_INVALID_CREDENTIALS = "Invalid email or password."


def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthService:

    def __init__(self, db: Client, email_service: EmailService | None = None):
        self.db = db
        self.audit = AuditService(db)
        self.email = email_service or EmailService()

    # =========================================================
    # Login
    # =========================================================

    def login(self, request: LoginRequest, ip_address: str | None = None) -> LoginData:
        user = self._get_user_by_email(str(request.email).lower(), str(request.email))

        if not user or not user.get("password_hash"):
            logger.info("auth.login_failed", extra={"reason": "unknown_user"})
            raise unauthorized(_INVALID_CREDENTIALS)

        if not verify_password(request.password, user["password_hash"]):
            logger.info("auth.login_failed", extra={"reason": "bad_password", "user_id": str(user["id"])})
            raise unauthorized(_INVALID_CREDENTIALS)

        # Checked after the password so an attacker cannot enumerate
        # deactivated accounts.
        if not user.get("is_active", False):
            logger.info("auth.login_failed", extra={"reason": "inactive", "user_id": str(user["id"])})
            raise unauthorized("User account is inactive.")

        self.db.table("users").update(
            {"last_login": datetime.now(timezone.utc).isoformat()}
        ).eq("id", user["id"]).execute()

        self.audit.log_action(str(user["id"]), "login", "user", str(user["id"]), "User logged in", ip_address=ip_address)

        return LoginData(
            access_token=self._access_token(user),
            refresh_token=self._refresh_token(user),
            token_type="bearer",
            user_id=str(user["id"]),
            name=user["name"],
            email=user["email"],
            role=UserRole(user["role"]),
        )

    # =========================================================
    # Logout
    # =========================================================

    def logout(self, user_id: str) -> None:
        """Stateless: the client discards its tokens. Audited only."""
        self.audit.log_action(user_id, "logout", "user", user_id, "User logged out")

    # =========================================================
    # Refresh
    # =========================================================

    def refresh_session(self, request: RefreshSessionRequest) -> RefreshSessionData:
        payload = decode_token(request.refresh_token, REFRESH_TOKEN_TYPE)

        user = self._get_user_by_id(payload["sub"])
        if not user:
            raise unauthorized("User no longer exists.")
        if not user.get("is_active", False):
            raise unauthorized("User account is inactive.")
        if int(user.get("token_version") or 0) != int(payload.get("ver") or 0):
            raise unauthorized("Session has been revoked. Please sign in again.")

        return RefreshSessionData(
            access_token=self._access_token(user),
            refresh_token=self._refresh_token(user),
            token_type="bearer",
        )

    # =========================================================
    # Registration
    # =========================================================

    def register_user(
        self,
        request: RegisterUserRequest,
        created_by: dict | None,
    ) -> RegisterUserData:
        """
        created_by is the authenticated admin, or None for public
        self-registration (only possible when ALLOW_PUBLIC_REGISTRATION).
        Self-registered accounts are always field officers.
        """
        role = request.role if created_by is not None else UserRole.OFFICER

        email = str(request.email).lower()
        if self._get_user_by_email(email, str(request.email)):
            raise conflict("A user with this email already exists.")

        response = self.db.table("users").insert(
            {
                "name": request.name,
                "email": email,
                "password_hash": hash_password(request.password),
                "role": role.value,
                "is_active": True,
            }
        ).execute()

        if not response.data:
            raise bad_request("Unable to create user.")

        user = response.data[0]
        self.audit.log_action(
            created_by["id"] if created_by else str(user["id"]),
            "create",
            "user",
            str(user["id"]),
            "User registered" if created_by is None else "User created by admin",
            {"role": role.value},
        )

        return RegisterUserData(
            id=str(user["id"]),
            name=user["name"],
            email=user["email"],
            role=UserRole(user["role"]),
            created_at=user["created_at"],
        )

    # =========================================================
    # Profile
    # =========================================================

    def get_profile(self, user_id: str) -> UserProfile:
        user = self._get_user_by_id(user_id)
        if not user:
            raise not_found("User not found.")
        return self._profile(user)

    def update_profile(self, user_id: str, request: UpdateProfileRequest) -> UserProfile:
        user = self._get_user_by_id(user_id)
        if not user:
            raise not_found("User not found.")

        update_data = {}
        if request.name is not None:
            update_data["name"] = request.name
        if request.phone_number is not None:
            update_data["phone_number"] = request.phone_number

        if not update_data:
            return self._profile(user)

        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        response = self.db.table("users").update(update_data).eq("id", user_id).execute()
        if not response.data:
            raise bad_request("Unable to update profile.")

        self.audit.log_action(user_id, "update", "user", user_id, "Profile updated", {"fields": sorted(update_data)})
        return self._profile(response.data[0])

    # =========================================================
    # Password change (authenticated)
    # =========================================================

    def change_password(self, user_id: str, request: ChangePasswordRequest) -> None:
        user = self._get_user_by_id(user_id)
        if not user:
            raise not_found("User not found.")

        if not verify_password(request.current_password, user.get("password_hash") or ""):
            raise unauthorized("Current password is incorrect.")

        self._set_password(user, request.new_password)
        self.audit.log_action(user_id, "update", "user", user_id, "Password changed")

    # =========================================================
    # Forgot / reset password
    # =========================================================

    def forgot_password(self, email: str) -> None:
        """
        Always returns None (the router answers with the same generic
        message whether or not the account exists).

        A random 256-bit token is generated; only its SHA-256 hash is
        stored. The raw token is sent by e-mail and never returned by the
        API or written to logs. When SMTP is not configured no token is
        stored and the event is logged.
        """
        user = self._get_user_by_email(email.lower(), email)
        if not user or not user.get("is_active", False):
            return None

        if not settings.smtp_configured:
            logger.warning(
                "auth.password_reset_unavailable",
                extra={"reason": "smtp_not_configured", "user_id": str(user["id"])},
            )
            return None

        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES)

        # Invalidate earlier unused tokens for this user.
        self.db.table("password_reset_tokens").update(
            {"used_at": datetime.now(timezone.utc).isoformat()}
        ).eq("user_id", user["id"]).is_("used_at", "null").execute()

        self.db.table("password_reset_tokens").insert(
            {
                "user_id": user["id"],
                "token_hash": _hash_reset_token(token),
                "expires_at": expires.isoformat(),
            }
        ).execute()

        link = f"{settings.PASSWORD_RESET_URL}?token={token}" if settings.PASSWORD_RESET_URL else token
        body = (
            "A password reset was requested for your MeterVision account.\n\n"
            f"Use this link (valid for {settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes):\n{link}\n\n"
            "If you did not request this, ignore this e-mail."
        )
        try:
            self.email.send(user["email"], "MeterVision password reset", body)
            logger.info("auth.password_reset_sent", extra={"user_id": str(user["id"])})
        except EmailNotConfigured:
            logger.warning("auth.password_reset_unavailable", extra={"reason": "smtp_not_configured"})
        except Exception as exc:  # noqa: BLE001 - delivery failure must not reveal anything to caller
            logger.error("auth.password_reset_email_failed", extra={"user_id": str(user["id"])}, exc_info=exc)
        return None

    def reset_password(self, request: ResetPasswordRequest) -> None:
        token_hash = _hash_reset_token(request.token)
        response = (
            self.db.table("password_reset_tokens")
            .select("*")
            .eq("token_hash", token_hash)
            .limit(1)
            .execute()
        )
        row = response.data[0] if response.data else None
        now = datetime.now(timezone.utc)

        if (
            not row
            or row.get("used_at")
            or datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00")) < now
        ):
            raise unauthorized("Invalid or expired reset token.")

        # Single use: mark used only if still unused (guards against races).
        claimed = (
            self.db.table("password_reset_tokens")
            .update({"used_at": now.isoformat()})
            .eq("id", row["id"])
            .is_("used_at", "null")
            .execute()
        )
        if not claimed.data:
            raise unauthorized("Invalid or expired reset token.")

        user = self._get_user_by_id(str(row["user_id"]))
        if not user or not user.get("is_active", False):
            raise unauthorized("Invalid or expired reset token.")

        self._set_password(user, request.new_password)
        self.audit.log_action(str(user["id"]), "update", "user", str(user["id"]), "Password reset via token")

    # =========================================================
    # Helpers
    # =========================================================

    def _set_password(self, user: dict, new_password: str) -> None:
        """Store a new hash and revoke every existing session."""
        response = (
            self.db.table("users")
            .update(
                {
                    "password_hash": hash_password(new_password),
                    "token_version": int(user.get("token_version") or 0) + 1,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("id", user["id"])
            .execute()
        )
        if not response.data:
            raise bad_request("Unable to update password.")

    def _get_user_by_email(self, email: str, original: str | None = None) -> dict | None:
        # Exact match (no ILIKE: '%' / '_' in user input would act as wildcards).
        # New accounts are stored lower-cased; `original` covers older rows
        # that were stored with the casing the user typed.
        for candidate in dict.fromkeys([email, original] if original else [email]):
            response = self.db.table("users").select("*").eq("email", candidate).limit(1).execute()
            if response.data:
                return response.data[0]
        return None

    def _get_user_by_id(self, user_id: str) -> dict | None:
        response = self.db.table("users").select("*").eq("id", user_id).limit(1).execute()
        return response.data[0] if response.data else None

    @staticmethod
    def _access_token(user: dict) -> str:
        return create_access_token(str(user["id"]), user["email"], user["role"], user.get("token_version") or 0)

    @staticmethod
    def _refresh_token(user: dict) -> str:
        return create_refresh_token(str(user["id"]), user["email"], user["role"], user.get("token_version") or 0)

    @staticmethod
    def _profile(user: dict) -> UserProfile:
        return UserProfile(
            id=str(user["id"]),
            name=user["name"],
            email=user["email"],
            role=UserRole(user["role"]),
            phone_number=user.get("phone_number"),
            last_login=user.get("last_login"),
            created_at=user["created_at"],
        )
