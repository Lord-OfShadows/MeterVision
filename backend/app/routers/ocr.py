"""
app/routers/ocr.py

  POST /ocr/process/{image_id}   officer (own reading), admin, lcr
  POST /ocr/save                 admin  (manual OCR record)
  PUT  /ocr/{ocr_id}/verify      admin, lcr
  GET  /ocr/{reading_id}         admin, lcr / officer (own reading)
"""

from fastapi import APIRouter, Depends
from supabase import Client

from app.core.deps import get_supabase
from app.core.security import require_admin, require_admin_or_lcr, require_any_role
from app.models.ocr import OCRResultCreate, OCRResultResponse, OCRVerification
from app.services.ocr_service import OCRService

router = APIRouter(prefix="/ocr", tags=["OCR"])


def get_ocr_service(db: Client = Depends(get_supabase)) -> OCRService:
    return OCRService(db)


@router.post("/process/{image_id}", response_model=OCRResultResponse)
def process_image(
    image_id: str,
    current_user: dict = Depends(require_any_role),
    service: OCRService = Depends(get_ocr_service),
):
    return service.process_image(current_user, image_id)


@router.post("/save", response_model=OCRResultResponse)
def save_result(
    request: OCRResultCreate,
    current_user: dict = Depends(require_admin),
    service: OCRService = Depends(get_ocr_service),
):
    return service.save_result(request, current_user["id"])


@router.put("/{ocr_id}/verify", response_model=OCRResultResponse)
def verify_result(
    ocr_id: str,
    request: OCRVerification,
    current_user: dict = Depends(require_admin_or_lcr),
    service: OCRService = Depends(get_ocr_service),
):
    return service.verify_result(current_user, ocr_id, request)


@router.get("/{reading_id}", response_model=OCRResultResponse)
def get_result(
    reading_id: str,
    current_user: dict = Depends(require_any_role),
    service: OCRService = Depends(get_ocr_service),
):
    return service.get_result(current_user, reading_id)
