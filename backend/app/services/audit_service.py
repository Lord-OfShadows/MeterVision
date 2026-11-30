"""
app/services/audit_service.py

Audit trail for security-sensitive and data-changing operations.

Consistency guarantees
----------------------
* Reading ingest, approval, rejection and LCR decisions are audited INSIDE
  the database functions of migration 015, in the same transaction as the
  change itself (atomic: no change without an audit row).
* Other mutations (user/consumer/assignment administration, image
  deletion, OCR verification, anomaly updates) are audited from Python
  right after the change succeeds. Those are two separate requests, so an
  audit write can fail after the change committed. Such failures are NOT
  swallowed: they are logged at ERROR level with the full audit payload
  (`audit.write_failed`) so they can be alerted on and replayed. The API
  call itself still succeeds, because the change has already happened and
  failing the response would only invite a duplicate retry.
"""

from __future__ import annotations

from typing import Any

from supabase import Client

from app.core.logging import get_logger
from app.models.audit import AuditLogFilter, AuditLogResponse

logger = get_logger(__name__)

_SECRET_KEYS = {
    "password",
    "new_password",
    "password_hash",
    "token",
    "access_token",
    "refresh_token",
    "reset_token",
}


def _sanitize(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    if not metadata:
        return None
    return {
        key: ("[REDACTED]" if key.lower() in _SECRET_KEYS else value)
        for key, value in metadata.items()
    }


class AuditService:

    def __init__(self, db: Client):
        self.db = db

    # ---------------------------------------------------------
    # Write
    # ---------------------------------------------------------

    def log_action(
        self,
        user_id: str | None,
        action: str,
        entity_type: str,
        entity_id: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> bool:
        payload = {
            "user_id": user_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "description": description,
            "metadata": _sanitize(metadata),
            "ip_address": ip_address,
        }
        try:
            response = self.db.table("audit_logs").insert(payload).execute()
            if not response.data:
                raise RuntimeError("audit insert returned no row")
            return True
        except Exception as exc:  # noqa: BLE001 - logged, see module docstring
            logger.error(
                "audit.write_failed",
                extra={"audit_payload": payload},
                exc_info=exc,
            )
            return False

    # ---------------------------------------------------------
    # Read
    # ---------------------------------------------------------

    def get_logs(
        self,
        filters: AuditLogFilter,
        start: int,
        end: int,
    ) -> tuple[list[AuditLogResponse], int | None]:
        query = self.db.table("audit_logs").select("*", count="exact")

        if filters.user_id:
            query = query.eq("user_id", filters.user_id)
        if filters.action:
            query = query.eq("action", filters.action)
        if filters.entity_type:
            query = query.eq("entity_type", filters.entity_type)
        if filters.entity_id:
            query = query.eq("entity_id", filters.entity_id)
        if filters.from_date:
            query = query.gte("created_at", filters.from_date.isoformat())
        if filters.to_date:
            query = query.lte("created_at", filters.to_date.isoformat())

        response = (
            query.order("created_at", desc=True)
            .order("id", desc=True)
            .range(start, end)
            .execute()
        )

        rows = [AuditLogResponse.model_validate(row) for row in (response.data or [])]
        return rows, response.count
