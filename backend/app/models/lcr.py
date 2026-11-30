from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from app.models.enums import LCRStatus


class AssignLCR(BaseModel):
    reading_id: str
    # Optional: leave empty to put the case in the shared LCR queue.
    lcr_user_id: Optional[str] = None
    anomaly_id: Optional[str] = None


class LCRDecision(BaseModel):
    # Kept for backward compatibility; the endpoint (approve / reject /
    # revisit) decides the resulting status.
    status: Optional[LCRStatus] = None
    remarks: Optional[str] = Field(default=None, max_length=1000)
    # Only allowed on approve: the value the reviewer read from the photo.
    corrected_reading: Optional[float] = Field(default=None, ge=0, le=99_999_999.99)

    @field_validator("corrected_reading")
    @classmethod
    def _precision(cls, value):
        if value is not None and round(value, 2) != value:
            raise ValueError("readings support at most 2 decimal places")
        return value


class LCRCaseResponse(BaseModel):
    id: str
    reading_id: str
    anomaly_id: Optional[str] = None
    assigned_to: Optional[str] = None
    status: LCRStatus
    remarks: Optional[str] = None
    corrected_reading: Optional[float] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: datetime
