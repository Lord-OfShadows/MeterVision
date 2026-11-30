"""
app/services/consumer_service.py

Consumers hold personal information (name, address, phone). Access:
  * admin / lcr : all consumers
  * officer     : only consumers actively assigned to them
Consumers are archived (deleted_at + is_active=false), never hard-deleted,
so their reading history is preserved.
"""

from __future__ import annotations

from datetime import datetime, timezone

from supabase import Client

from app.core.exceptions import bad_request, conflict, not_found
from app.models.consumer import (
    ConsumerCreate,
    ConsumerResponse,
    ConsumerSearchRequest,
    ConsumerUpdate,
)
from app.services.access_service import AccessService, is_privileged
from app.services.audit_service import AuditService


def _escape_like(value: str) -> str:
    """Escape LIKE wildcards so user input is matched literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ConsumerService:

    def __init__(self, db: Client):
        self.db = db
        self.access = AccessService(db)
        self.audit = AuditService(db)

    # =========================================================
    # CREATE
    # =========================================================

    def create_consumer(self, request: ConsumerCreate, admin_id: str) -> ConsumerResponse:
        if self._consumer_exists(request.consumer_number):
            raise conflict("Consumer already exists.")

        payload = {
            "consumer_number": request.consumer_number,
            "account_number": request.account_number,
            "consumer_name": request.consumer_name,
            "address": request.address,
            "phone_number": request.phone_number,
            "meter_number": request.meter_number,
            "meter_type": request.meter_type.value,
            "subdivision": request.subdivision,
            "feeder": request.feeder,
            "cycle": request.cycle,
            "previous_reading": request.previous_reading,
        }
        response = self.db.table("consumers").insert(payload).execute()
        if not response.data:
            raise bad_request("Unable to create consumer.")

        consumer = response.data[0]
        self.audit.log_action(admin_id, "create", "consumer", str(consumer["id"]), "Consumer created")
        return self._consumer_to_response(consumer)

    # =========================================================
    # READ
    # =========================================================

    def get_consumer(self, user: dict, consumer_id: str) -> ConsumerResponse:
        self.access.ensure_consumer_access(user, consumer_id)
        consumer = self._get_consumer_record(consumer_id)
        if consumer.get("deleted_at") and not is_privileged(user):
            raise not_found("Consumer not found.")
        return self._consumer_to_response(consumer)

    def get_all_consumers(
        self,
        user: dict,
        start: int,
        end: int,
        include_archived: bool = False,
    ) -> tuple[list[ConsumerResponse], int | None]:
        query = self.db.table("consumers").select("*", count="exact")
        query = self._scope(query, user, include_archived)
        if query is None:
            return [], 0

        response = (
            query.order("created_at", desc=True)
            .order("id")
            .range(start, end)
            .execute()
        )
        return [self._consumer_to_response(row) for row in (response.data or [])], response.count

    def search_consumers(
        self,
        user: dict,
        request: ConsumerSearchRequest,
        start: int,
        end: int,
    ) -> tuple[list[ConsumerResponse], int | None]:
        query = self.db.table("consumers").select("*", count="exact")
        query = self._scope(query, user, include_archived=False)
        if query is None:
            return [], 0

        for column in ("consumer_number", "account_number", "consumer_name", "subdivision"):
            value = getattr(request, column)
            if value:
                query = query.ilike(column, f"%{_escape_like(value)}%")

        response = (
            query.order("consumer_name")
            .order("id")
            .range(start, end)
            .execute()
        )
        return [self._consumer_to_response(row) for row in (response.data or [])], response.count

    # =========================================================
    # UPDATE
    # =========================================================

    def update_consumer(self, consumer_id: str, request: ConsumerUpdate, admin_id: str) -> ConsumerResponse:
        consumer = self._get_consumer_record(consumer_id)
        if consumer.get("deleted_at"):
            raise conflict("Archived consumers cannot be edited.")

        update_data = {
            field: value
            for field, value in request.model_dump(exclude_unset=True).items()
            if value is not None
        }
        if not update_data:
            return self._consumer_to_response(consumer)

        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        response = self.db.table("consumers").update(update_data).eq("id", consumer_id).execute()
        if not response.data:
            raise bad_request("Unable to update consumer.")

        self.audit.log_action(
            admin_id, "update", "consumer", consumer_id, "Consumer updated",
            {"fields": sorted(k for k in update_data if k != "updated_at")},
        )
        return self._consumer_to_response(response.data[0])

    # =========================================================
    # ARCHIVE (soft delete)
    # =========================================================

    def archive_consumer(self, consumer_id: str, admin_id: str) -> dict:
        consumer = self._get_consumer_record(consumer_id)
        if consumer.get("deleted_at"):
            return {"message": "Consumer is already archived."}

        now = datetime.now(timezone.utc).isoformat()
        response = (
            self.db.table("consumers")
            .update({"deleted_at": now, "is_active": False, "updated_at": now})
            .eq("id", consumer_id)
            .execute()
        )
        if not response.data:
            raise bad_request("Unable to archive consumer.")

        # Remove it from officers' rounds; history rows are untouched.
        self.db.table("officer_assignments").update({"is_active": False}).eq("consumer_id", consumer_id).execute()

        self.audit.log_action(admin_id, "delete", "consumer", consumer_id, "Consumer archived (soft delete)")
        return {"message": "Consumer archived successfully. Reading history is preserved."}

    # =========================================================
    # HELPERS
    # =========================================================

    def _scope(self, query, user: dict, include_archived: bool):
        """Apply role scoping. Returns None when the result must be empty."""
        if is_privileged(user):
            if not include_archived:
                query = query.is_("deleted_at", "null")
            return query

        consumer_ids = self.access.assigned_consumer_ids(user["id"])
        if not consumer_ids:
            return None
        return (
            query.in_("id", consumer_ids)
            .is_("deleted_at", "null")
            .eq("is_active", True)
        )

    def _consumer_exists(self, consumer_number: str) -> bool:
        response = (
            self.db.table("consumers")
            .select("id")
            .eq("consumer_number", consumer_number)
            .limit(1)
            .execute()
        )
        return bool(response.data)

    def _get_consumer_record(self, consumer_id: str) -> dict:
        response = self.db.table("consumers").select("*").eq("id", consumer_id).limit(1).execute()
        if not response.data:
            raise not_found("Consumer not found.")
        return response.data[0]

    @staticmethod
    def _consumer_to_response(consumer: dict) -> ConsumerResponse:
        return ConsumerResponse(
            id=str(consumer["id"]),
            consumer_number=consumer["consumer_number"],
            account_number=consumer.get("account_number") or "",
            consumer_name=consumer["consumer_name"],
            address=consumer["address"],
            phone_number=consumer.get("phone_number"),
            meter_number=consumer["meter_number"],
            meter_type=consumer["meter_type"],
            subdivision=consumer.get("subdivision"),
            feeder=consumer.get("feeder"),
            cycle=consumer.get("cycle"),
            previous_reading=(
                float(consumer["previous_reading"]) if consumer.get("previous_reading") is not None else None
            ),
            is_active=bool(consumer.get("is_active", True)) and not consumer.get("deleted_at"),
            archived_at=consumer.get("deleted_at"),
        )
