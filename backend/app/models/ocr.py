from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.models.enums import AIClassification, OCRStatus


class OCRResultCreate(BaseModel):
    """Manual OCR record (admin only)."""

    reading_id: str
    predicted_reading: Optional[str] = Field(default=None, max_length=30)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    status: OCRStatus
    model_version: Optional[str] = Field(default=None, max_length=50)
    classification: Optional[AIClassification] = None


class OCRVerification(BaseModel):
    # The reading the reviewer confirms from the photo. Must be a valid
    # meter reading (digits, optional "." and up to 2 decimals).
    corrected_reading: str = Field(min_length=1, max_length=30)
    remarks: Optional[str] = Field(default=None, max_length=500)


class OCRResultResponse(BaseModel):
    id: str
    reading_id: str
    image_id: Optional[str] = None

    # ---- OCR execution ----
    # success        : confident reading from a photo classified "ok"
    # low_confidence : OCR ran but the result is not reliable enough to
    #                  validate automatically (low confidence, unreadable,
    #                  disagreeing sources, or a poor-quality photo)
    # failed         : the pipeline could not run (stored only for manual saves)
    # verified       : a reviewer confirmed/corrected the reading
    status: OCRStatus
    predicted_reading: Optional[str] = None      # raw machine reading, never overwritten
    confidence: Optional[float] = None
    reading_source: Optional[str] = None
    model_version: Optional[str] = None
    classification: Optional[AIClassification] = None
    quality_category: Optional[str] = None       # ok | blur | reflection | mismatch | irrelevant
    meter_type: Optional[str] = None             # digital | electromechanical | unknown
    processing_time_ms: Optional[int] = None
    processed_at: datetime

    # ---- Validation against the officer's reading ----
    validation_status: Optional[str] = None      # pending | match | mismatch | inconclusive | unsupported
    officer_reading: Optional[float] = None
    reading_difference: Optional[float] = None
    meter_number_check: Optional[str] = None     # match | mismatch | not_found | inconclusive

    # ---- Reviewer verification ----
    verified_reading: Optional[str] = None
    verified_by: Optional[str] = None
    verified_at: Optional[datetime] = None
    verification_remarks: Optional[str] = None

    raw_output: Optional[dict[str, Any]] = None
