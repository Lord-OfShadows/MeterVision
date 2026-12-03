"""
AI-suggestion feedback attached to a submitted reading (migration 017).

Sent by the field app inside `ReadingCreate` / `OfflineReading` as the
optional `ai_feedback` object. It is metadata for measuring the model; it
never changes the reading. An invalid `ai_feedback` object is DROPPED (the
reading itself is still accepted), so a client-side bug in this optional
field can never block a submission.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

logger = logging.getLogger(__name__)

AIOutcome = Literal["accepted", "edited", "rejected", "not_offered", "unavailable"]
AIDecision = Literal["auto_suggest", "needs_confirmation", "manual"]
AIDisplayType = Literal["lit_lcd", "unlit_lcd", "drum", "unknown"]
SUGGESTION_SHOWN = {"accepted", "edited", "rejected"}


def _strip_leading_zeros(text: str) -> str:
    t = text.lstrip("0")
    return t if t else "0"


class AIFeedback(BaseModel):
    outcome: AIOutcome
    decision: Optional[AIDecision] = None
    suggested_reading: Optional[str] = Field(default=None, pattern=r"^[0-9]{1,30}$")
    display_type: Optional[AIDisplayType] = None
    reasons: Optional[List[str]] = Field(default=None, max_length=20)
    detector_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    reader_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    variant_agreement: Optional[float] = Field(default=None, ge=0, le=1)
    model_version: Optional[str] = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9._:+\-]{1,80}$")

    @field_validator("suggested_reading")
    @classmethod
    def _normalise(cls, v: Optional[str]) -> Optional[str]:
        return _strip_leading_zeros(v) if v is not None else None

    @field_validator("reasons")
    @classmethod
    def _reason_codes(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is None:
            return None
        import re

        for code in v:
            if not re.fullmatch(r"[a-z0-9_:]{1,64}", code):
                raise ValueError("reasons must be machine codes")
        return v

    @field_validator("detector_confidence", "reader_confidence", "variant_agreement")
    @classmethod
    def _round(cls, v: Optional[float]) -> Optional[float]:
        return round(v, 4) if v is not None else None

    @model_validator(mode="after")
    def _consistent(self):
        # mirrors the CHECK constraints of reading_ai_feedback
        if self.outcome in SUGGESTION_SHOWN:
            if self.suggested_reading is None or self.decision not in ("auto_suggest", "needs_confirmation"):
                raise ValueError("accepted/edited/rejected require a suggested_reading and a suggesting decision")
        elif self.suggested_reading is not None:
            raise ValueError("not_offered/unavailable must not carry a suggested_reading")
        if self.outcome == "not_offered" and self.decision != "manual":
            raise ValueError("not_offered requires decision 'manual'")
        return self


def drop_invalid_feedback(value, handler):
    """Wrap-validator for the optional `ai_feedback` field: invalid -> None (logged, no payload)."""
    if value is None:
        return None
    try:
        return handler(value)
    except (ValidationError, ValueError, TypeError) as exc:
        logger.info("ai_feedback.invalid_dropped", extra={"error": type(exc).__name__})
        return None


class AIFeedbackResponse(BaseModel):
    outcome: AIOutcome
    decision: Optional[AIDecision] = None
    suggested_reading: Optional[str] = None
    display_type: Optional[str] = None
    reasons: List[str] = []
    detector_confidence: Optional[float] = None
    reader_confidence: Optional[float] = None
    variant_agreement: Optional[float] = None
    model_version: Optional[str] = None
    created_at: Optional[datetime] = None
    # Derived: does the suggestion equal the reading the OFFICER submitted
    # (original_reading_value if a reviewer later corrected it)? None when no
    # suggestion was shown. Informational only.
    matches_officer_reading: Optional[bool] = None
