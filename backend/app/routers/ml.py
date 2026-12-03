"""
app/routers/ml.py

  POST /api/v1/ml/read-meter   officer, admin (LCR and other roles: 403)

Returns a SUGGESTED reading with a decision. It never creates or submits a
reading: the officer confirms or edits it in the app, which then uses the
normal readings endpoints.
"""

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.core.security import ADMIN, OFFICER, require_role
from app.models.ml import MeterReadResponse
from app.services.meter_reader_service import MeterReaderService

router = APIRouter(prefix="/api/v1/ml", tags=["ML"])

# Field officers use it while capturing; admins for diagnostics. LCR reviewers and
# any other role get 403 (they review the stored reading, not a live suggestion).
require_ml_reader = require_role(OFFICER, ADMIN)


def get_meter_reader_service() -> MeterReaderService:
    return MeterReaderService()


@router.post("/read-meter", response_model=MeterReadResponse)
def read_meter(
    file: UploadFile = File(..., description="meter photo (JPEG, PNG or WEBP); same field name as /images/upload"),
    meter_id: Optional[str] = Form(None, max_length=64),
    account_id: Optional[str] = Form(None, max_length=64),
    metadata: Optional[str] = Form(None, description="optional JSON object string, e.g. capture time / device"),
    current_user: dict = Depends(require_ml_reader),
    service: MeterReaderService = Depends(get_meter_reader_service),
):
    return service.read_meter(file, meter_id=meter_id, account_id=account_id, metadata=metadata)
