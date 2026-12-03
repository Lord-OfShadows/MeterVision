from datetime import datetime, timedelta, timezone
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.ai_feedback import AIFeedback, AIFeedbackResponse, drop_invalid_feedback
from app.models.anomaly import AnomalyResponse
from app.models.enums import ReadingStatus
from app.models.image import ImageResponse
from app.models.lcr import LCRCaseResponse
from app.models.ocr import OCRResultResponse

MAX_READING = 99_999_999.99  # NUMERIC(10,2)


def _check_captured_at(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    # allow for device clock skew, but not readings "from the future"
    if value > datetime.now(timezone.utc) + timedelta(hours=24):
        raise ValueError("captured_at is in the future")
    return value


def _check_precision(value: Optional[float]) -> Optional[float]:
    if value is None:
        return value
    if round(value, 2) != value:
        raise ValueError("readings support at most 2 decimal places")
    return value


class _Coordinates(BaseModel):
    # GPS may be unavailable; send null - never 0,0.
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def _pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must both be provided or both be null")
        if self.latitude == 0 and self.longitude == 0:
            raise ValueError("0,0 is not a valid location; send null when GPS is unavailable")
        return self


class ReadingCreate(_Coordinates):
    consumer_id: str
    reading_value: float = Field(..., ge=0, le=MAX_READING)
    captured_at: datetime
    # Stable id generated on the device at capture time; makes retries safe.
    client_reading_id: Optional[UUID] = None
    # Optional AI-suggestion feedback (migration 017). Metadata only: it never
    # changes reading_value; an invalid object is dropped, never a 422.
    ai_feedback: Optional[AIFeedback] = None

    _precision = field_validator("reading_value")(_check_precision)
    _captured = field_validator("captured_at")(_check_captured_at)
    _ai_feedback = field_validator("ai_feedback", mode="wrap")(drop_invalid_feedback)


class ReadingUpdate(_Coordinates):
    reading_value: Optional[float] = Field(default=None, ge=0, le=MAX_READING)
    # Only 'pending' / 'review' may be set here; approval and rejection go
    # through their own endpoints so the baseline and audit stay correct.
    status: Optional[ReadingStatus] = None

    _precision = field_validator("reading_value")(_check_precision)


class ReadingApproval(BaseModel):
    # Kept for backward compatibility with existing clients; the endpoint
    # decides the resulting status.
    status: Optional[ReadingStatus] = None
    remarks: Optional[str] = Field(default=None, max_length=1000)
    corrected_reading: Optional[float] = Field(default=None, ge=0, le=MAX_READING)

    _precision = field_validator("corrected_reading")(_check_precision)


class ReadingResponse(BaseModel):
    id: str
    consumer_id: str
    officer_id: str
    reading_value: float
    previous_reading: Optional[float] = None
    units_consumed: Optional[float] = None
    status: ReadingStatus
    created_at: datetime
    captured_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    client_reading_id: Optional[str] = None
    original_reading_value: Optional[float] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_remarks: Optional[str] = None


class ConsumerSummary(BaseModel):
    id: str
    consumer_number: str
    consumer_name: str
    meter_number: str
    meter_type: Optional[str] = None
    subdivision: Optional[str] = None


class ReadingDetailResponse(BaseModel):
    reading: ReadingResponse
    consumer: Optional[ConsumerSummary] = None
    image: Optional[ImageResponse] = None
    ocr: Optional[OCRResultResponse] = None
    # Most relevant anomaly (open first, then newest) - kept for old clients
    anomaly: Optional[AnomalyResponse] = None
    anomalies: List[AnomalyResponse] = []
    lcr_case: Optional[LCRCaseResponse] = None
    # AI suggestion made in the field and what the officer did with it (017).
    # Informational; reading.reading_value is the authoritative value.
    ai_feedback: Optional[AIFeedbackResponse] = None


class BulkAssignment(BaseModel):
    reading_ids: List[str] = Field(..., min_length=1, max_length=500)
    assigned_to: str


class ReadingFilter(BaseModel):
    status: Optional[ReadingStatus] = None
    officer_id: Optional[str] = None
    consumer_id: Optional[str] = None
    subdivision: Optional[str] = None
    from_date: Optional[datetime] = None
    to_date: Optional[datetime] = None
