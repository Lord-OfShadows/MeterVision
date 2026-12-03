from datetime import datetime
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import SyncStatus
from app.models.ai_feedback import AIFeedback, drop_invalid_feedback
from app.models.reading import MAX_READING, _check_captured_at, _Coordinates


class OfflineReading(_Coordinates):
    # Stable UUID generated on the device when the reading was captured and
    # reused on every retry. `local_id` is accepted for older app builds
    # when it is itself a UUID.
    client_reading_id: Optional[UUID] = None
    local_id: Optional[str] = None
    consumer_id: str
    reading_value: float = Field(..., ge=0, le=MAX_READING)
    captured_at: datetime
    # Informational only (path on the device); the photo is uploaded via
    # POST /images/upload after the reading is accepted.
    image_path: Optional[str] = None
    # Optional AI-suggestion feedback (migration 017); older app builds omit it.
    # An invalid object is dropped - the reading still syncs.
    ai_feedback: Optional[AIFeedback] = None

    _captured = field_validator("captured_at")(_check_captured_at)
    _ai_feedback = field_validator("ai_feedback", mode="wrap")(drop_invalid_feedback)

    @model_validator(mode="after")
    def _resolve_client_id(self):
        if self.client_reading_id is None and self.local_id:
            try:
                self.client_reading_id = UUID(self.local_id)
            except ValueError:
                pass
        if self.client_reading_id is None:
            raise ValueError("client_reading_id (UUID generated at capture time) is required")
        if round(self.reading_value, 2) != self.reading_value:
            raise ValueError("readings support at most 2 decimal places")
        return self


class SyncRequest(BaseModel):
    reading: OfflineReading


class BulkSyncRequest(BaseModel):
    readings: List[OfflineReading] = Field(..., min_length=1)


SyncResultKind = Literal["created", "duplicate", "conflict", "failed"]


class SyncQueueResponse(BaseModel):
    """
    One sync record / per-item sync result.

    result:
      created   - new reading stored (sync status 'pending' until its photo
                  is uploaded and processed)
      duplicate - this client_reading_id was already stored with the same
                  data; nothing changed, continue with reading_id
      conflict  - this client_reading_id was used for DIFFERENT data;
                  permanent failure, the server copy is unchanged
      failed    - rejected (validation / permission) or server error;
                  `retryable` tells the client whether to retry later

    status (sync_queue.sync_status):
      pending - received, photo/OCR processing not finished
      success - photo uploaded and processed
      failed  - processing failed and needs attention
    """

    id: Optional[str] = None
    device_id: Optional[str] = None
    reading_id: Optional[str] = None
    client_reading_id: Optional[str] = None
    status: Optional[SyncStatus] = None
    retry_count: int = 0
    last_error: Optional[str] = None
    created_at: Optional[datetime] = None
    result: Optional[SyncResultKind] = None
    retryable: bool = False
    error: Optional[str] = None
    reading_status: Optional[str] = None
