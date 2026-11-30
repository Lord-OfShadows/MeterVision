"""
app/services/review_service.py

Routes a reading to human review when automated checks find a problem:

  1. record each finding as an anomaly (de-duplicated per reading + type)
  2. move the reading from 'pending' to 'review' (conditional update - an
     already approved/rejected reading is never touched)
  3. open an LCR case for the reading if none is open (unique index makes
     this idempotent)
  4. notify LCR reviewers (and admins for high-severity findings)

Each step is individually idempotent, so a retry (OCR re-run, sync retry)
converges to the same state without duplicates. The steps are separate
PostgREST calls, not one transaction: if a step fails the error is logged
and the next run of the same check completes it.
"""

from __future__ import annotations

from supabase import Client

from app.core.db_errors import is_unique_violation
from app.core.logging import get_logger
from app.models.enums import NotificationType, UserRole
from app.services.anomaly_service import AnomalyService
from app.services.notification_service import NotificationService
from app.services.validation_rules import AnomalyFinding

logger = get_logger(__name__)

_SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2}


class ReviewService:

    def __init__(self, db: Client):
        self.db = db
        self.anomalies = AnomalyService(db)
        self.notifications = NotificationService(db)

    def route_for_review(
        self,
        reading_id: str,
        findings: list[AnomalyFinding],
        detected_by: str = "system",
    ) -> dict:
        if not findings:
            return {"routed": False, "anomalies": []}

        recorded = []
        for finding in findings:
            row, created = self.anomalies.record(reading_id, finding, detected_by)
            recorded.append({"id": str(row.get("id")) if row.get("id") else None,
                             "type": finding.anomaly_type, "created": created})

        self.db.table("meter_readings").update({"reading_status": "review"}).eq(
            "id", reading_id
        ).eq("reading_status", "pending").execute()

        worst = max(findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 0))
        anomaly_id = next((r["id"] for r in recorded if r["type"] == worst.anomaly_type), None)
        case_id = self._ensure_open_case(reading_id, anomaly_id)

        types = ", ".join(sorted({f.anomaly_type for f in findings}))
        self.notifications.notify_role(
            UserRole.LCR,
            "Reading needs review",
            f"A meter reading was flagged for review ({types}).",
            NotificationType.ANOMALY,
            dedupe_key=f"review:{reading_id}",
            entity_type="meter_reading",
            entity_id=reading_id,
        )
        if worst.severity == "high":
            self.notifications.notify_role(
                UserRole.ADMIN,
                "High-severity anomaly",
                f"A meter reading was flagged: {worst.reason}",
                NotificationType.ANOMALY,
                dedupe_key=f"anomaly-high:{reading_id}",
                entity_type="meter_reading",
                entity_id=reading_id,
            )

        return {"routed": True, "anomalies": recorded, "lcr_case_id": case_id}

    def _ensure_open_case(self, reading_id: str, anomaly_id: str | None) -> str | None:
        existing = (
            self.db.table("lcr_cases")
            .select("id")
            .eq("reading_id", reading_id)
            .in_("status", ["pending", "revisit_required"])
            .limit(1)
            .execute()
        )
        if existing.data:
            return str(existing.data[0]["id"])

        try:
            response = (
                self.db.table("lcr_cases")
                .insert({"reading_id": reading_id, "anomaly_id": anomaly_id, "status": "pending"})
                .execute()
            )
        except Exception as exc:  # noqa: BLE001
            if is_unique_violation(exc):  # created concurrently
                return None
            logger.error("review.lcr_case_create_failed", extra={"reading_id": reading_id}, exc_info=exc)
            return None

        case_id = str(response.data[0]["id"]) if response.data else None
        if case_id:
            self.notifications.notify_role(
                UserRole.LCR,
                "New LCR case",
                "A new verification case is waiting in the LCR queue.",
                NotificationType.LCR,
                dedupe_key=f"lcr-created:{case_id}",
                entity_type="lcr_case",
                entity_id=case_id,
            )
        return case_id
