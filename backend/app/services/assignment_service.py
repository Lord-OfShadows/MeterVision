"""
app/services/assignment_service.py

Admin management of officer -> consumer assignments (officer_assignments).
Assignments are deactivated, never deleted, so history stays intact.
"""

from __future__ import annotations

from supabase import Client

from app.core.exceptions import bad_request, not_found
from app.core.security import OFFICER
from app.models.assignment import AssignmentCreate, AssignmentResponse
from app.services.audit_service import AuditService
from app.services.notification_service import NotificationService
from app.models.enums import NotificationType


class AssignmentService:

    def __init__(self, db: Client):
        self.db = db
        self.audit = AuditService(db)
        self.notifications = NotificationService(db)

    def assign(self, request: AssignmentCreate, admin_id: str) -> list[AssignmentResponse]:
        officer = (
            self.db.table("users")
            .select("id, role, is_active")
            .eq("id", request.officer_id)
            .limit(1)
            .execute()
        )
        if not officer.data:
            raise not_found("Officer not found.")
        if officer.data[0]["role"] != OFFICER or not officer.data[0].get("is_active"):
            raise bad_request("Consumers can only be assigned to active field officers.")

        consumer_ids = sorted(set(request.consumer_ids))
        consumers = (
            self.db.table("consumers")
            .select("id")
            .in_("id", consumer_ids)
            .is_("deleted_at", "null")
            .execute()
        )
        found = {str(row["id"]) for row in (consumers.data or [])}
        missing = [cid for cid in consumer_ids if cid not in found]
        if missing:
            raise bad_request("Some consumers do not exist or are archived.", errors=missing)

        rows = [
            {
                "officer_id": request.officer_id,
                "consumer_id": cid,
                "assigned_by": admin_id,
                "is_active": True,
            }
            for cid in consumer_ids
        ]
        response = (
            self.db.table("officer_assignments")
            .upsert(rows, on_conflict="officer_id,consumer_id")
            .execute()
        )

        self.audit.log_action(
            admin_id,
            "create",
            "officer_assignment",
            None,
            "Consumers assigned to officer",
            {"officer_id": request.officer_id, "consumer_ids": consumer_ids},
        )
        self.notifications.notify_users(
            [request.officer_id],
            "New consumers assigned",
            f"{len(consumer_ids)} consumer(s) were added to your round.",
            NotificationType.ASSIGNMENT,
            dedupe_key=f"assignment:{request.officer_id}:{','.join(consumer_ids)}"[:200],
        )
        return [self._to_response(row) for row in (response.data or [])]

    def list(
        self,
        officer_id: str | None,
        consumer_id: str | None,
        active_only: bool,
        start: int,
        end: int,
    ) -> tuple[list[AssignmentResponse], int | None]:
        query = self.db.table("officer_assignments").select("*", count="exact")
        if officer_id:
            query = query.eq("officer_id", officer_id)
        if consumer_id:
            query = query.eq("consumer_id", consumer_id)
        if active_only:
            query = query.eq("is_active", True)
        response = (
            query.order("assigned_at", desc=True)
            .order("id", desc=True)
            .range(start, end)
            .execute()
        )
        return [self._to_response(row) for row in (response.data or [])], response.count

    def deactivate(self, assignment_id: str, admin_id: str) -> AssignmentResponse:
        response = (
            self.db.table("officer_assignments")
            .update({"is_active": False})
            .eq("id", assignment_id)
            .execute()
        )
        if not response.data:
            raise not_found("Assignment not found.")
        row = response.data[0]
        self.audit.log_action(
            admin_id,
            "delete",
            "officer_assignment",
            assignment_id,
            "Assignment deactivated",
            {"officer_id": str(row["officer_id"]), "consumer_id": str(row["consumer_id"])},
        )
        return self._to_response(row)

    @staticmethod
    def _to_response(row: dict) -> AssignmentResponse:
        return AssignmentResponse(
            id=str(row["id"]),
            officer_id=str(row["officer_id"]),
            consumer_id=str(row["consumer_id"]),
            assigned_by=str(row["assigned_by"]) if row.get("assigned_by") else None,
            assigned_at=row.get("assigned_at"),
            is_active=bool(row.get("is_active", True)),
        )
