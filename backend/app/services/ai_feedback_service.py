"""
app/services/ai_feedback_service.py

Records and reads the AI-suggestion feedback of a reading (table
reading_ai_feedback, migration 017).

Rules
  * Never raises: feedback is optional metadata. Any failure (including the
    migration not being applied yet) is logged and the reading is unaffected.
  * Never changes meter_readings. reading_value stays authoritative.
  * Outcome sanity: 'accepted' with a suggestion that differs from the
    submitted value is stored as 'edited' (and vice versa), so evaluation is
    not skewed by a client bug.
  * Logs carry ids and codes only - no readings, names or account data.
"""

from __future__ import annotations

from decimal import Decimal

from supabase import Client

from app.core.logging import get_logger
from app.models.ai_feedback import AIFeedback, AIFeedbackResponse

logger = get_logger(__name__)


def officer_value_text(row: dict) -> str | None:
    """The value the officer submitted, as digits (12345.0 -> '12345', 12345.5 -> '12345.5')."""
    raw = row.get("original_reading_value")
    if raw is None:
        raw = row.get("reading_value")
    if raw is None:
        return None
    d = Decimal(str(raw)).normalize()
    if d == d.to_integral_value():
        return str(int(d))
    return format(d, "f")


class AIFeedbackService:

    def __init__(self, db: Client):
        self.db = db

    def record(self, user: dict, reading: dict, feedback: AIFeedback) -> str | None:
        """Returns recorded | exists | skipped, or None on error. Never raises."""
        try:
            outcome = feedback.outcome
            submitted = officer_value_text(reading)
            if outcome in ("accepted", "edited") and submitted is not None and feedback.suggested_reading is not None:
                fixed = "accepted" if feedback.suggested_reading == submitted else "edited"
                if fixed != outcome:
                    logger.info("ai_feedback.outcome_adjusted",
                                extra={"reading_id": reading.get("id"), "from": outcome, "to": fixed})
                    outcome = fixed
            response = self.db.rpc("mv_record_ai_feedback", {
                "p_reading_id": reading["id"],
                "p_officer_id": user["id"],
                "p_outcome": outcome,
                "p_decision": feedback.decision,
                "p_suggested_reading": feedback.suggested_reading,
                "p_model_version": feedback.model_version,
                "p_display_type": feedback.display_type,
                "p_reasons": feedback.reasons,
                "p_detector_confidence": feedback.detector_confidence,
                "p_reader_confidence": feedback.reader_confidence,
                "p_variant_agreement": feedback.variant_agreement,
            }).execute()
            data = response.data[0] if isinstance(response.data, list) and response.data else response.data
            result = (data or {}).get("result")
            logger.info("ai_feedback.recorded",
                        extra={"reading_id": reading.get("id"), "result": result, "outcome": outcome})
            return result
        except Exception as exc:  # noqa: BLE001 - metadata must never fail a submission
            logger.warning("ai_feedback.record_failed",
                           extra={"reading_id": reading.get("id"), "error": type(exc).__name__})
            return None

    def get_for_reading(self, reading: dict) -> AIFeedbackResponse | None:
        """Never raises; None when there is no row (or the table does not exist yet)."""
        try:
            rows = (self.db.table("reading_ai_feedback").select("*")
                    .eq("reading_id", reading["id"]).limit(1).execute())
        except Exception as exc:  # noqa: BLE001
            logger.warning("ai_feedback.read_failed", extra={"reading_id": reading.get("id"), "error": type(exc).__name__})
            return None
        if not rows.data:
            return None
        row = rows.data[0]
        suggested = row.get("suggested_reading")
        submitted = officer_value_text(reading)
        num = lambda k: float(row[k]) if row.get(k) is not None else None
        return AIFeedbackResponse(
            outcome=row["outcome"], decision=row.get("decision"), suggested_reading=suggested,
            display_type=row.get("display_type"), reasons=list(row.get("reasons") or []),
            detector_confidence=num("detector_confidence"), reader_confidence=num("reader_confidence"),
            variant_agreement=num("variant_agreement"), model_version=row.get("model_version"),
            created_at=row.get("created_at"),
            matches_officer_reading=(suggested == submitted) if (suggested is not None and submitted is not None) else None,
        )
