"""
app/services/anomaly_service.py

Anomaly storage, listing and resolution, plus automatic recording of the
rule findings from app.services.validation_rules.

De-duplication: anomalies are unique per (reading_id, anomaly_type)
(migration 014). Recording the same finding twice - e.g. when OCR is
re-run or a sync is retried - returns the existing row. A resolved
anomaly is not re-opened by a repeat detection.
"""

from __future__ import annotations

from datetime import datetime, timezone

from supabase import Client

from app.core.config import settings
from app.core.db_errors import is_unique_violation
from app.core.exceptions import bad_request, not_found
from app.core.logging import get_logger
from app.models.anomaly import AnomalyCreate, AnomalyResponse, AnomalyUpdate
from app.services.audit_service import AuditService
from app.services.validation_rules import AnomalyFinding, detect_consumption_anomalies

logger = get_logger(__name__)


class AnomalyService:

    def __init__(self, db: Client):
        self.db = db
        self.audit = AuditService(db)

    # =====================================================
    # MANUAL CREATE (admin / lcr)
    # =====================================================

    def create_anomaly(self, request: AnomalyCreate, actor_id: str) -> AnomalyResponse:
        reading = self.db.table("meter_readings").select("id").eq("id", request.reading_id).limit(1).execute()
        if not reading.data:
            raise not_found("Reading not found.")

        try:
            response = (
                self.db.table("anomalies")
                .insert(
                    {
                        "reading_id": request.reading_id,
                        "anomaly_type": request.anomaly_type,
                        "reason": request.reason,
                        "severity": request.severity,
                        "status": request.status.value,
                        "detected_by": "manual",
                    }
                )
                .execute()
            )
        except Exception as exc:  # noqa: BLE001
            if is_unique_violation(exc):
                raise bad_request("An anomaly of this type already exists for the reading.")
            raise
        if not response.data:
            raise bad_request("Unable to create anomaly.")

        row = response.data[0]
        self.audit.log_action(actor_id, "create", "anomaly", str(row["id"]), "Anomaly flagged manually",
                              {"reading_id": request.reading_id, "severity": request.severity})
        return self._to_response(row)

    # =====================================================
    # AUTOMATIC RECORDING
    # =====================================================

    def record(self, reading_id: str, finding: AnomalyFinding, detected_by: str = "system") -> tuple[dict, bool]:
        """Insert the finding if not present. Returns (row, created)."""
        payload = {
            "reading_id": reading_id,
            "anomaly_type": finding.anomaly_type,
            "reason": finding.reason,
            "severity": finding.severity,
            "status": "pending",
            "detected_by": detected_by,
            "details": finding.details,
        }
        response = (
            self.db.table("anomalies")
            .upsert(payload, on_conflict="reading_id,anomaly_type", ignore_duplicates=True)
            .execute()
        )
        if response.data:
            return response.data[0], True

        existing = (
            self.db.table("anomalies")
            .select("*")
            .eq("reading_id", reading_id)
            .eq("anomaly_type", finding.anomaly_type)
            .limit(1)
            .execute()
        )
        return (existing.data[0] if existing.data else payload), False

    def consumption_findings(self, reading: dict) -> list[AnomalyFinding]:
        """Negative / unusually high consumption against approved history."""
        captured = reading.get("captured_at") or reading.get("created_at")

        history = (
            self.db.table("meter_readings")
            .select("reading_value, units_consumed, captured_at")
            .eq("consumer_id", reading["consumer_id"])
            .eq("reading_status", "completed")
            .neq("id", reading["id"])
            .lt("captured_at", captured)
            .order("captured_at", desc=True)
            .limit(settings.ANOMALY_HISTORY_WINDOW)
            .execute()
        )
        rows = history.data or []

        previous = float(rows[0]["reading_value"]) if rows else (
            float(reading["previous_reading"]) if reading.get("previous_reading") is not None else None
        )
        units = [float(r["units_consumed"]) for r in rows if r.get("units_consumed") is not None]

        return detect_consumption_anomalies(
            float(reading["reading_value"]),
            previous,
            units,
            multiplier=settings.ANOMALY_MULTIPLIER,
            min_history=settings.ANOMALY_MIN_HISTORY,
        )

    # =====================================================
    # READ
    # =====================================================

    def list_anomalies(
        self,
        start: int,
        end: int,
        status: str | None = None,
        severity: str | None = None,
        reading_id: str | None = None,
    ) -> tuple[list[AnomalyResponse], int | None]:
        query = self.db.table("anomalies").select("*", count="exact")
        if status:
            query = query.eq("status", status)
        if severity:
            query = query.eq("severity", severity)
        if reading_id:
            query = query.eq("reading_id", reading_id)
        response = query.order("created_at", desc=True).order("id").range(start, end).execute()
        return [self._to_response(row) for row in (response.data or [])], response.count

    def get_anomaly(self, anomaly_id: str) -> AnomalyResponse:
        return self._to_response(self._get(anomaly_id))

    # =====================================================
    # UPDATE / RESOLVE
    # =====================================================

    def update_anomaly(self, anomaly_id: str, request: AnomalyUpdate, actor_id: str) -> AnomalyResponse:
        current = self._get(anomaly_id)

        update_data: dict = {}
        if request.reason is not None:
            update_data["reason"] = request.reason
        if request.severity is not None:
            update_data["severity"] = request.severity
        if request.status is not None and request.status.value != current["status"]:
            update_data["status"] = request.status.value
            if request.status.value == "resolved":
                update_data["resolved_at"] = datetime.now(timezone.utc).isoformat()
                update_data["resolved_by"] = actor_id
            else:
                update_data["resolved_at"] = None
                update_data["resolved_by"] = None

        if not update_data:
            return self._to_response(current)

        response = self.db.table("anomalies").update(update_data).eq("id", anomaly_id).execute()
        if not response.data:
            raise bad_request("Unable to update anomaly.")

        self.audit.log_action(
            actor_id, "update", "anomaly", anomaly_id, "Anomaly updated",
            {"fields": sorted(update_data), "status": update_data.get("status")},
        )
        return self._to_response(response.data[0])

    # =====================================================
    # HELPERS
    # =====================================================

    def _get(self, anomaly_id: str) -> dict:
        response = self.db.table("anomalies").select("*").eq("id", anomaly_id).limit(1).execute()
        if not response.data:
            raise not_found("Anomaly not found.")
        return response.data[0]

    @staticmethod
    def _to_response(row: dict) -> AnomalyResponse:
        return AnomalyResponse(
            id=str(row["id"]),
            reading_id=str(row["reading_id"]),
            anomaly_type=row.get("anomaly_type"),
            reason=row.get("reason") or "",
            severity=row.get("severity"),
            status=row.get("status") or "pending",
            detected_by=row.get("detected_by"),
            details=row.get("details"),
            created_at=row["created_at"],
            resolved_at=row.get("resolved_at"),
        )
