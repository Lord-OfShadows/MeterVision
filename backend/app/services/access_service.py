"""
app/services/access_service.py

Row-level authorization rules shared by services. Role checks on the
endpoint itself live in the routers (require_role); this module answers
"may THIS user touch THIS record".

Rules
-----
* admin  - every consumer and reading.
* lcr    - read access to every consumer and reading (reviewers need it).
* officer- only consumers with an ACTIVE row in officer_assignments, and
           only readings they submitted themselves.
"""

from __future__ import annotations

from supabase import Client

from app.core.exceptions import forbidden, not_found
from app.core.security import ADMIN, LCR, OFFICER

PRIVILEGED_ROLES = {ADMIN, LCR}


def is_privileged(user: dict) -> bool:
    return user.get("role") in PRIVILEGED_ROLES


def is_officer(user: dict) -> bool:
    return user.get("role") == OFFICER


class AccessService:

    def __init__(self, db: Client):
        self.db = db

    # ---------------------------------------------------------
    # Assignments
    # ---------------------------------------------------------

    def assigned_consumer_ids(self, officer_id: str) -> list[str]:
        response = (
            self.db.table("officer_assignments")
            .select("consumer_id")
            .eq("officer_id", officer_id)
            .eq("is_active", True)
            .execute()
        )
        return [str(row["consumer_id"]) for row in (response.data or [])]

    def is_assigned(self, officer_id: str, consumer_id: str) -> bool:
        response = (
            self.db.table("officer_assignments")
            .select("id")
            .eq("officer_id", officer_id)
            .eq("consumer_id", consumer_id)
            .eq("is_active", True)
            .limit(1)
            .execute()
        )
        return bool(response.data)

    # ---------------------------------------------------------
    # Guards
    # ---------------------------------------------------------

    def ensure_consumer_access(self, user: dict, consumer_id: str) -> None:
        if is_privileged(user):
            return
        if is_officer(user) and self.is_assigned(user["id"], consumer_id):
            return
        # 404 rather than 403 so officers cannot probe which consumer IDs exist.
        raise not_found("Consumer not found.")

    def ensure_can_submit_for(self, user: dict, consumer_id: str) -> None:
        if user.get("role") == ADMIN:
            return
        if is_officer(user) and self.is_assigned(user["id"], consumer_id):
            return
        raise forbidden("You are not assigned to this consumer.")

    def ensure_reading_access(self, user: dict, reading: dict) -> None:
        if is_privileged(user):
            return
        if is_officer(user) and str(reading.get("officer_id")) == user["id"]:
            return
        raise not_found("Reading not found.")

    def get_reading_for_user(self, user: dict, reading_id: str) -> dict:
        response = (
            self.db.table("meter_readings")
            .select("*")
            .eq("id", reading_id)
            .limit(1)
            .execute()
        )
        if not response.data:
            raise not_found("Reading not found.")
        reading = response.data[0]
        self.ensure_reading_access(user, reading)
        return reading
