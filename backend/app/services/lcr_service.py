"""
app/services/lcr_service.py

LCR (verification) cases.

* Admins create/assign cases; cases opened automatically by review routing
  start unassigned (shared queue).
* LCR reviewers see cases assigned to them plus unassigned ones; admins see
  everything.
* Decisions (approve / reject / revisit) run in mv_lcr_decide: reading,
  consumer baseline, anomalies, case and audit row change together. The
  same decision repeated is a no-op; a different decision on a closed case
  is a 409.
"""

from __future__ import annotations

from supabase import Client

from app.core.db_errors import is_unique_violation
from app.core.exceptions import bad_request, conflict, not_found
from app.core.security import LCR
from app.models.enums import LCRStatus, NotificationType
from app.models.lcr import AssignLCR, LCRCaseResponse, LCRDecision
from app.services.audit_service import AuditService
from app.services.notification_service import NotificationService
from app.services.workflow_service import WorkflowService


class LCRService:

    def __init__(self, db: Client):
        self.db = db
        self.workflow = WorkflowService(db)
        self.notifications = NotificationService(db)
        self.audit = AuditService(db)

    # =========================================================
    # CREATE / ASSIGN (admin)
    # =========================================================

    def assign_case(self, request: AssignLCR, admin_id: str) -> LCRCaseResponse:
        reading = (
            self.db.table("meter_readings").select("id, reading_status")
            .eq("id", request.reading_id).limit(1).execute()
        )
        if not reading.data:
            raise not_found("Reading not found.")
        if reading.data[0]["reading_status"] in ("completed", "rejected"):
            raise conflict("The reading has already been reviewed.")

        if request.lcr_user_id:
            reviewer = (
                self.db.table("users").select("id, role, is_active")
                .eq("id", request.lcr_user_id).limit(1).execute()
            )
            if not reviewer.data or reviewer.data[0]["role"] != LCR or not reviewer.data[0].get("is_active"):
                raise bad_request("Cases can only be assigned to an active LCR reviewer.")

        open_case = (
            self.db.table("lcr_cases").select("*").eq("reading_id", request.reading_id)
            .in_("status", ["pending", "revisit_required"]).limit(1).execute()
        )
        if open_case.data:
            # Re-assign the existing open case instead of opening a second one.
            response = (
                self.db.table("lcr_cases").update({"assigned_to": request.lcr_user_id})
                .eq("id", open_case.data[0]["id"]).execute()
            )
        else:
            try:
                response = (
                    self.db.table("lcr_cases")
                    .insert(
                        {
                            "reading_id": request.reading_id,
                            "anomaly_id": request.anomaly_id,
                            "assigned_to": request.lcr_user_id,
                            "status": LCRStatus.PENDING.value,
                        }
                    )
                    .execute()
                )
            except Exception as exc:  # noqa: BLE001
                if is_unique_violation(exc):
                    raise conflict("An open LCR case already exists for this reading.")
                raise

        if not response.data:
            raise bad_request("Unable to create LCR case.")

        self.db.table("meter_readings").update({"reading_status": "review"}).eq(
            "id", request.reading_id
        ).eq("reading_status", "pending").execute()

        case = response.data[0]
        self.audit.log_action(
            admin_id, "create", "lcr_case", str(case["id"]), "LCR case assigned",
            {"reading_id": request.reading_id, "assigned_to": request.lcr_user_id},
        )
        if request.lcr_user_id:
            self.notifications.notify_users(
                [request.lcr_user_id],
                "LCR case assigned to you",
                "A meter reading has been assigned to you for verification.",
                NotificationType.LCR,
                dedupe_key=f"lcr-assigned:{case['id']}:{request.lcr_user_id}",
                entity_type="lcr_case",
                entity_id=str(case["id"]),
            )
        return self.case_to_response(case)

    # =========================================================
    # DECISIONS
    # =========================================================

    def decide(self, user: dict, case_id: str, decision: LCRStatus, request: LCRDecision) -> LCRCaseResponse:
        if request.status is not None and request.status != decision:
            raise bad_request(f"This endpoint records '{decision.value}', not '{request.status.value}'.")
        if decision != LCRStatus.APPROVED and request.corrected_reading is not None:
            raise bad_request("A corrected reading can only be supplied when approving.")
        if decision == LCRStatus.REVISIT_REQUIRED and not (request.remarks or "").strip():
            raise bad_request("Remarks are required when requesting a revisit.")

        result = self.workflow.lcr_decide(
            case_id,
            user["id"],
            user["role"],
            decision.value,
            request.corrected_reading,
            request.remarks,
        )

        case = self._get_case(case_id)
        if not result.get("already_decided"):
            self._notify_officer(case, decision)
        return self.case_to_response(case)

    def _notify_officer(self, case: dict, decision: LCRStatus) -> None:
        reading = (
            self.db.table("meter_readings").select("officer_id")
            .eq("id", case["reading_id"]).limit(1).execute()
        )
        if not reading.data:
            return
        messages = {
            LCRStatus.APPROVED: ("Reading approved", "Your meter reading was verified and approved."),
            LCRStatus.REJECTED: ("Reading rejected", "Your meter reading was rejected during verification."),
            LCRStatus.REVISIT_REQUIRED: ("Revisit required", "A meter reading needs a revisit. Check the remarks."),
        }
        title, message = messages[decision]
        self.notifications.notify_users(
            [str(reading.data[0]["officer_id"])],
            title,
            message,
            NotificationType.LCR,
            dedupe_key=f"lcr-decision:{case['id']}:{decision.value}",
            entity_type="meter_reading",
            entity_id=str(case["reading_id"]),
        )

    # =========================================================
    # READ
    # =========================================================

    def get_case(self, user: dict, case_id: str) -> LCRCaseResponse:
        case = self._get_case(case_id)
        if user["role"] == LCR and case.get("assigned_to") and str(case["assigned_to"]) != user["id"]:
            raise not_found("LCR case not found.")
        return self.case_to_response(case)

    def list_cases(
        self,
        user: dict,
        start: int,
        end: int,
        status: LCRStatus | None = None,
        mine_only: bool = False,
    ) -> tuple[list[LCRCaseResponse], int | None]:
        query = self.db.table("lcr_cases").select("*", count="exact")
        if status is not None:
            query = query.eq("status", status.value)
        if user["role"] == LCR:
            if mine_only:
                query = query.eq("assigned_to", user["id"])
            else:
                query = query.or_(f"assigned_to.eq.{user['id']},assigned_to.is.null")
        response = query.order("created_at", desc=True).order("id").range(start, end).execute()
        return [self.case_to_response(row) for row in (response.data or [])], response.count

    # =========================================================
    # HELPERS
    # =========================================================

    def _get_case(self, case_id: str) -> dict:
        response = self.db.table("lcr_cases").select("*").eq("id", case_id).limit(1).execute()
        if not response.data:
            raise not_found("LCR case not found.")
        return response.data[0]

    @staticmethod
    def case_to_response(case: dict) -> LCRCaseResponse:
        return LCRCaseResponse(
            id=str(case["id"]),
            reading_id=str(case["reading_id"]),
            anomaly_id=str(case["anomaly_id"]) if case.get("anomaly_id") else None,
            assigned_to=str(case["assigned_to"]) if case.get("assigned_to") else None,
            status=case["status"],
            remarks=case.get("remarks"),
            corrected_reading=float(case["corrected_reading"]) if case.get("corrected_reading") is not None else None,
            reviewed_by=str(case["reviewed_by"]) if case.get("reviewed_by") else None,
            reviewed_at=case.get("reviewed_at"),
            created_at=case.get("created_at"),
            updated_at=case.get("reviewed_at") or case["created_at"],
        )
