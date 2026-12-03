"""
app/services/reading_service.py

Meter readings: submission, listing, review decisions.

* Submission goes through mv_ingest_reading (idempotent on
  client_reading_id). Consumption anomalies are checked right after a new
  reading is stored.
* Approval / rejection go through mv_approve_reading / mv_reject_reading,
  which update the reading, the consumer baseline, anomalies, any open LCR
  case and the audit log in one transaction.
* Officers only see and edit their own readings, and only while pending.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from supabase import Client

from app.core.exceptions import bad_request, conflict, forbidden, not_found, validation_error
from app.core.logging import get_logger
from app.core.security import ADMIN, OFFICER
from app.models.anomaly import AnomalyResponse
from app.models.enums import ReadingStatus
from app.models.image import ImageResponse
from app.models.reading import (
    BulkAssignment,
    ConsumerSummary,
    ReadingApproval,
    ReadingCreate,
    ReadingDetailResponse,
    ReadingFilter,
    ReadingResponse,
    ReadingUpdate,
)
from app.services.access_service import AccessService, is_officer
from app.services.anomaly_service import AnomalyService
from app.services.audit_service import AuditService
from app.services.review_service import ReviewService
from app.services.workflow_service import WorkflowService

logger = get_logger(__name__)


class ReadingService:

    def __init__(self, db: Client):
        self.db = db
        self.access = AccessService(db)
        self.workflow = WorkflowService(db)
        self.anomalies = AnomalyService(db)
        self.review = ReviewService(db)
        self.audit = AuditService(db)

    # =========================================================
    # CREATE
    # =========================================================

    def create_reading(
        self,
        user: dict,
        request: ReadingCreate,
        device_id: str | None = None,
        track_sync: bool = False,
    ) -> tuple[ReadingResponse, str, str | None]:
        """Returns (reading, result, sync_id). result: created | duplicate."""
        self.access.ensure_can_submit_for(user, request.consumer_id)

        result = self.workflow.ingest_reading(
            client_reading_id=request.client_reading_id or uuid4(),
            consumer_id=request.consumer_id,
            officer_id=user["id"],
            reading_value=request.reading_value,
            latitude=request.latitude,
            longitude=request.longitude,
            captured_at=request.captured_at,
            device_id=device_id,
            track_sync=track_sync,
        )

        outcome = result.get("result")
        reading_id = str(result.get("reading_id"))
        if outcome == "conflict":
            raise conflict(
                "This client_reading_id was already used for a different reading. "
                "Generate a new id for a new reading."
            )

        reading = self._get_reading_record(reading_id)
        if outcome == "created":
            self.run_consumption_checks(reading)
        if request.ai_feedback is not None:
            # Optional metadata (migration 017): separate table, never raises,
            # never touches reading_value / units / anomalies / LCR. Also on
            # 'duplicate' so an offline retry can attach it (first write wins).
            from app.services.ai_feedback_service import AIFeedbackService

            AIFeedbackService(self.db).record(user, reading, request.ai_feedback)

        sync_id = str(result["sync_id"]) if result.get("sync_id") else None
        return self._reading_to_response(reading), outcome, sync_id

    def run_consumption_checks(self, reading: dict) -> None:
        try:
            findings = self.anomalies.consumption_findings(reading)
            if findings:
                self.review.route_for_review(str(reading["id"]), findings)
        except Exception as exc:  # noqa: BLE001 - checks must not lose a stored reading
            logger.error("reading.consumption_check_failed", extra={"reading_id": str(reading["id"])}, exc_info=exc)

    # =========================================================
    # READ
    # =========================================================

    def get_reading(self, user: dict, reading_id: str) -> ReadingResponse:
        return self._reading_to_response(self.access.get_reading_for_user(user, reading_id))

    def get_reading_details(self, user: dict, reading_id: str) -> ReadingDetailResponse:
        from app.services.image_service import ImageService
        from app.services.lcr_service import LCRService
        from app.services.ocr_service import OCRService

        reading = self.access.get_reading_for_user(user, reading_id)

        consumer = self.db.table("consumers").select(
            "id, consumer_number, consumer_name, meter_number, meter_type, subdivision"
        ).eq("id", reading["consumer_id"]).limit(1).execute()

        image_rows = (
            self.db.table("meter_images").select("*").eq("reading_id", reading_id)
            .order("uploaded_at", desc=True).limit(1).execute()
        )
        ocr_rows = self.db.table("ocr_results").select("*").eq("reading_id", reading_id).limit(1).execute()
        anomaly_rows = (
            self.db.table("anomalies").select("*").eq("reading_id", reading_id)
            .order("created_at", desc=True).execute()
        )
        case_rows = (
            self.db.table("lcr_cases").select("*").eq("reading_id", reading_id)
            .order("created_at", desc=True).limit(1).execute()
        )

        image: ImageResponse | None = None
        if image_rows.data:
            image = ImageService(self.db)._image_to_response(image_rows.data[0])

        anomalies = [AnomalyService._to_response(row) for row in (anomaly_rows.data or [])]
        anomalies.sort(key=lambda a: (a.status != "pending", -a.created_at.timestamp()))

        return ReadingDetailResponse(
            reading=self._reading_to_response(reading),
            consumer=ConsumerSummary(**{k: (str(v) if k == "id" else v) for k, v in consumer.data[0].items()})
            if consumer.data else None,
            image=image,
            ocr=OCRService.row_to_response(ocr_rows.data[0]) if ocr_rows.data else None,
            anomaly=anomalies[0] if anomalies else None,
            anomalies=anomalies,
            lcr_case=LCRService.case_to_response(case_rows.data[0]) if case_rows.data else None,
            ai_feedback=self._ai_feedback(reading),
        )

    def _ai_feedback(self, reading: dict):
        from app.services.ai_feedback_service import AIFeedbackService

        return AIFeedbackService(self.db).get_for_reading(reading)

    def list_readings(
        self,
        user: dict,
        filters: ReadingFilter,
        start: int,
        end: int,
    ) -> tuple[list[ReadingResponse], int | None]:
        select = "*"
        if filters.subdivision:
            # Inner-join the consumer so the subdivision filter applies in SQL
            # and composes with paging and counts.
            select = "*, consumers!inner(subdivision)"

        query = self.db.table("meter_readings").select(select, count="exact")

        if is_officer(user):
            query = query.eq("officer_id", user["id"])  # officers: own readings only
        elif filters.officer_id:
            query = query.eq("officer_id", filters.officer_id)

        if filters.status is not None:
            query = query.eq("reading_status", filters.status.value)
        if filters.consumer_id:
            query = query.eq("consumer_id", filters.consumer_id)
        if filters.subdivision:
            query = query.eq("consumers.subdivision", filters.subdivision)
        if filters.from_date:
            query = query.gte("created_at", filters.from_date.isoformat())
        if filters.to_date:
            query = query.lte("created_at", filters.to_date.isoformat())

        response = query.order("created_at", desc=True).order("id").range(start, end).execute()
        return [self._reading_to_response(row) for row in (response.data or [])], response.count

    # =========================================================
    # UPDATE
    # =========================================================

    def update_reading(self, user: dict, reading_id: str, request: ReadingUpdate) -> ReadingResponse:
        reading = self.access.get_reading_for_user(user, reading_id)
        status = reading["reading_status"]

        if status in (ReadingStatus.COMPLETED.value, ReadingStatus.REJECTED.value):
            raise conflict("Reviewed readings cannot be edited.")

        if user["role"] == OFFICER:
            if status != ReadingStatus.PENDING.value:
                raise forbidden("Only pending readings can be edited by the officer.")
            if request.status is not None:
                raise forbidden("Officers cannot change the reading status.")
        elif user["role"] != ADMIN:
            raise forbidden("You do not have permission to edit readings.")

        if request.status is not None and request.status not in (ReadingStatus.PENDING, ReadingStatus.REVIEW):
            raise validation_error("Use the approve / reject endpoints to complete or reject a reading.")

        update_data: dict = {}
        fields = request.model_dump(exclude_unset=True)

        if request.reading_value is not None and request.reading_value != float(reading["reading_value"]):
            update_data["reading_value"] = request.reading_value
            previous = reading.get("previous_reading")
            if previous is not None:
                units = request.reading_value - float(previous)
                update_data["units_consumed"] = units if units >= 0 else None
        if "latitude" in fields:
            update_data["latitude"] = request.latitude
            update_data["longitude"] = request.longitude
        if request.status is not None:
            update_data["reading_status"] = request.status.value

        if not update_data:
            return self._reading_to_response(reading)

        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        response = (
            self.db.table("meter_readings").update(update_data)
            .eq("id", reading_id)
            .in_("reading_status", ["pending", "review"])
            .execute()
        )
        if not response.data:
            raise conflict("The reading changed while you were editing it. Reload and try again.")

        self.audit.log_action(
            user["id"], "update", "meter_reading", reading_id, "Reading edited",
            {"fields": sorted(k for k in update_data if k != "updated_at"),
             "old_value": float(reading["reading_value"]), "new_value": update_data.get("reading_value")},
        )

        updated = response.data[0]
        if "reading_value" in update_data:
            from app.services.ocr_service import OCRService

            OCRService(self.db).revalidate(updated)
            self.run_consumption_checks(updated)
            updated = self._get_reading_record(reading_id)
        return self._reading_to_response(updated)

    # =========================================================
    # APPROVE / REJECT
    # =========================================================

    def approve_reading(self, user: dict, reading_id: str, request: ReadingApproval) -> ReadingResponse:
        if request.status is not None and request.status != ReadingStatus.COMPLETED:
            raise validation_error("The approve endpoint only accepts status 'completed'.")
        self._get_reading_record(reading_id)
        self.workflow.approve_reading(reading_id, user["id"], request.remarks, request.corrected_reading)
        return self._reading_to_response(self._get_reading_record(reading_id))

    def reject_reading(self, user: dict, reading_id: str, request: ReadingApproval) -> ReadingResponse:
        if request.status is not None and request.status != ReadingStatus.REJECTED:
            raise validation_error("The reject endpoint only accepts status 'rejected'.")
        if request.corrected_reading is not None:
            raise validation_error("A corrected reading cannot be supplied when rejecting.")
        self._get_reading_record(reading_id)
        self.workflow.reject_reading(reading_id, user["id"], request.remarks)
        return self._reading_to_response(self._get_reading_record(reading_id))

    # =========================================================
    # BULK ASSIGN (admin)
    # =========================================================

    def bulk_assign(self, admin_id: str, request: BulkAssignment) -> list[ReadingResponse]:
        officer = (
            self.db.table("users").select("id, role, is_active").eq("id", request.assigned_to)
            .limit(1).execute()
        )
        if not officer.data or officer.data[0]["role"] != OFFICER or not officer.data[0].get("is_active"):
            raise bad_request("Readings can only be assigned to an active field officer.")

        response = (
            self.db.table("meter_readings")
            .update({"officer_id": request.assigned_to, "updated_at": datetime.now(timezone.utc).isoformat()})
            .in_("id", request.reading_ids)
            .in_("reading_status", ["pending", "review"])
            .execute()
        )
        updated = response.data or []
        self.audit.log_action(
            admin_id, "update", "meter_reading", None, "Readings reassigned",
            {"assigned_to": request.assigned_to, "requested": len(request.reading_ids), "updated": len(updated)},
        )
        return [self._reading_to_response(row) for row in updated]

    # =========================================================
    # DERIVED VALUES
    # =========================================================

    def calculate_units(self, user: dict, reading_id: str) -> dict:
        reading = self.access.get_reading_for_user(user, reading_id)
        previous = reading.get("previous_reading")
        current = float(reading["reading_value"])
        units = None if previous is None else current - float(previous)
        return {
            "reading_id": reading_id,
            "previous_reading": float(previous) if previous is not None else None,
            "reading_value": current,
            "units_consumed": units if units is None or units >= 0 else None,
            "negative_consumption": units is not None and units < 0,
        }

    def detect_anomaly(self, user: dict, reading_id: str) -> dict:
        """Evaluate the consumption rules now (read-only) and list the
        anomalies already recorded for the reading."""
        reading = self.access.get_reading_for_user(user, reading_id)
        findings = self.anomalies.consumption_findings(reading)
        recorded = (
            self.db.table("anomalies").select("*").eq("reading_id", reading_id)
            .order("created_at", desc=True).execute()
        )
        records: list[AnomalyResponse] = [AnomalyService._to_response(r) for r in (recorded.data or [])]
        return {
            "reading_id": reading_id,
            "anomaly": bool(findings) or any(r.status == "pending" for r in records),
            "reason": findings[0].reason if findings else (records[0].reason if records else None),
            "findings": [{"type": f.anomaly_type, "severity": f.severity, "reason": f.reason} for f in findings],
            "recorded": [r.model_dump(mode="json") for r in records],
        }

    # =========================================================
    # HELPERS
    # =========================================================

    def _get_reading_record(self, reading_id: str) -> dict:
        response = self.db.table("meter_readings").select("*").eq("id", reading_id).limit(1).execute()
        if not response.data:
            raise not_found("Reading not found.")
        return response.data[0]

    @staticmethod
    def _reading_to_response(reading: dict) -> ReadingResponse:
        def num(key):
            return float(reading[key]) if reading.get(key) is not None else None

        return ReadingResponse(
            id=str(reading["id"]),
            consumer_id=str(reading["consumer_id"]),
            officer_id=str(reading["officer_id"]),
            reading_value=float(reading["reading_value"]),
            previous_reading=num("previous_reading"),
            units_consumed=num("units_consumed"),
            status=reading["reading_status"],
            created_at=reading["created_at"],
            captured_at=reading.get("captured_at"),
            updated_at=reading.get("updated_at"),
            latitude=num("latitude"),
            longitude=num("longitude"),
            client_reading_id=str(reading["client_reading_id"]) if reading.get("client_reading_id") else None,
            original_reading_value=num("original_reading_value"),
            reviewed_by=str(reading["reviewed_by"]) if reading.get("reviewed_by") else None,
            reviewed_at=reading.get("reviewed_at"),
            review_remarks=reading.get("review_remarks"),
        )
