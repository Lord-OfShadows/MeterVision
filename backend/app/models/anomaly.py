from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import AnomalyStatus

Severity = Literal["low", "medium", "high"]


class AnomalyCreate(BaseModel):
    reading_id: str
    reason: str = Field(..., min_length=1, max_length=1000)
    severity: Severity
    anomaly_type: str = Field(default="manual", min_length=1, max_length=50)
    status: AnomalyStatus = AnomalyStatus.PENDING


class AnomalyUpdate(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=1000)
    severity: Optional[Severity] = None
    status: Optional[AnomalyStatus] = None


class AnomalyResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    reading_id: str
    anomaly_type: Optional[str] = None
    reason: Optional[str] = ""
    severity: Optional[str] = None
    status: AnomalyStatus
    detected_by: Optional[str] = None
    details: Optional[dict[str, Any]] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None
