"""
app/services/user_service.py

Admin user management. Users are deactivated, never deleted.
"""

from __future__ import annotations

from datetime import datetime, timezone

from supabase import Client

from app.core.exceptions import bad_request, conflict, not_found
from app.core.security import hash_password
from app.models.enums import UserRole
from app.models.users import UserCreate, UserResponse, UserUpdate
from app.services.audit_service import AuditService


class UserService:

    def __init__(self, db: Client):
        self.db = db
        self.audit = AuditService(db)

    def create_user(self, request: UserCreate, admin_id: str) -> UserResponse:
        email = str(request.email).lower()
        existing = self.db.table("users").select("id").eq("email", email).limit(1).execute()
        if existing.data:
            raise conflict("Email already exists.")

        response = (
            self.db.table("users")
            .insert(
                {
                    "name": request.name,
                    "email": email,
                    "password_hash": hash_password(request.password),
                    "role": request.role.value,
                    "phone_number": request.phone_number,
                    "is_active": True,
                }
            )
            .execute()
        )
        if not response.data:
            raise bad_request("Unable to create user.")

        user = response.data[0]
        self.audit.log_action(admin_id, "create", "user", str(user["id"]), "User created", {"role": request.role.value})
        return self._to_response(user)

    def get_users(
        self,
        start: int,
        end: int,
        role: UserRole | None = None,
        include_inactive: bool = True,
    ) -> tuple[list[UserResponse], int | None]:
        query = self.db.table("users").select("*", count="exact")
        if role is not None:
            query = query.eq("role", role.value)
        if not include_inactive:
            query = query.eq("is_active", True)
        response = query.order("created_at", desc=True).order("id").range(start, end).execute()
        return [self._to_response(row) for row in (response.data or [])], response.count

    def get_officers(self) -> list[UserResponse]:
        response = (
            self.db.table("users")
            .select("*")
            .eq("role", UserRole.OFFICER.value)
            .eq("is_active", True)
            .order("name")
            .execute()
        )
        return [self._to_response(row) for row in (response.data or [])]

    def get_user(self, user_id: str) -> UserResponse:
        return self._to_response(self._get(user_id))

    def update_user(self, user_id: str, request: UserUpdate, admin_id: str) -> UserResponse:
        user = self._get(user_id)

        update_data: dict = {}
        if request.name is not None:
            update_data["name"] = request.name
        if request.phone_number is not None:
            update_data["phone_number"] = request.phone_number
        if request.role is not None and request.role.value != user["role"]:
            if user_id == admin_id:
                raise bad_request("You cannot change your own role.")
            update_data["role"] = request.role.value

        if not update_data:
            return self._to_response(user)

        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        response = self.db.table("users").update(update_data).eq("id", user_id).execute()
        if not response.data:
            raise bad_request("Unable to update user.")

        self.audit.log_action(
            admin_id, "update", "user", user_id, "User updated",
            {"fields": sorted(k for k in update_data if k != "updated_at"), "role": update_data.get("role")},
        )
        return self._to_response(response.data[0])

    def deactivate_user(self, user_id: str, admin_id: str) -> dict:
        if user_id == admin_id:
            raise bad_request("You cannot deactivate your own account.")

        user = self._get(user_id)
        if not user.get("is_active", False):
            return {"message": "User is already inactive."}

        response = (
            self.db.table("users")
            .update(
                {
                    "is_active": False,
                    # Revoke all outstanding tokens immediately.
                    "token_version": int(user.get("token_version") or 0) + 1,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("id", user_id)
            .execute()
        )
        if not response.data:
            raise bad_request("Unable to deactivate user.")

        self.audit.log_action(admin_id, "delete", "user", user_id, "User deactivated")
        return {"message": "User deactivated successfully."}

    def _get(self, user_id: str) -> dict:
        response = self.db.table("users").select("*").eq("id", user_id).limit(1).execute()
        if not response.data:
            raise not_found("User not found.")
        return response.data[0]

    @staticmethod
    def _to_response(user: dict) -> UserResponse:
        return UserResponse(
            id=str(user["id"]),
            name=user["name"],
            email=user["email"],
            role=user["role"],
            phone_number=user.get("phone_number"),
            is_active=bool(user.get("is_active", True)),
        )
