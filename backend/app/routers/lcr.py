"""
app/routers/lcr.py

  POST /lcr/                    admin             create / (re)assign a case
  GET  /lcr/                    admin (all) / lcr (assigned to me + unassigned)
  GET  /lcr/{id}                admin / lcr
  PUT  /lcr/{id}/approve        admin / lcr (assigned or unassigned)
  PUT  /lcr/{id}/reject         admin / lcr
  PUT  /lcr/{id}/revisit        admin / lcr
"""

from fastapi import APIRouter, Depends, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import require_admin, require_admin_or_lcr
from app.models.enums import LCRStatus
from app.models.lcr import AssignLCR, LCRCaseResponse, LCRDecision
from app.services.lcr_service import LCRService

router = APIRouter(prefix="/lcr", tags=["LCR"])


def get_lcr_service(db: Client = Depends(get_supabase)) -> LCRService:
    return LCRService(db)


@router.post("/", response_model=LCRCaseResponse, status_code=201)
def create_case(
    request: AssignLCR,
    current_user: dict = Depends(require_admin),
    service: LCRService = Depends(get_lcr_service),
):
    return service.assign_case(request, current_user["id"])


@router.get("/", response_model=list[LCRCaseResponse])
def list_cases(
    response: Response,
    status: LCRStatus | None = None,
    mine_only: bool = False,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_admin_or_lcr),
    service: LCRService = Depends(get_lcr_service),
):
    rows, total = service.list_cases(current_user, paging.start, paging.end, status, mine_only)
    set_page_headers(response, paging, total)
    return rows


@router.get("/{case_id}", response_model=LCRCaseResponse)
def get_case(
    case_id: str,
    current_user: dict = Depends(require_admin_or_lcr),
    service: LCRService = Depends(get_lcr_service),
):
    return service.get_case(current_user, case_id)


@router.put("/{case_id}/approve", response_model=LCRCaseResponse)
def approve_case(
    case_id: str,
    request: LCRDecision,
    current_user: dict = Depends(require_admin_or_lcr),
    service: LCRService = Depends(get_lcr_service),
):
    return service.decide(current_user, case_id, LCRStatus.APPROVED, request)


@router.put("/{case_id}/reject", response_model=LCRCaseResponse)
def reject_case(
    case_id: str,
    request: LCRDecision,
    current_user: dict = Depends(require_admin_or_lcr),
    service: LCRService = Depends(get_lcr_service),
):
    return service.decide(current_user, case_id, LCRStatus.REJECTED, request)


@router.put("/{case_id}/revisit", response_model=LCRCaseResponse)
def revisit_case(
    case_id: str,
    request: LCRDecision,
    current_user: dict = Depends(require_admin_or_lcr),
    service: LCRService = Depends(get_lcr_service),
):
    return service.decide(current_user, case_id, LCRStatus.REVISIT_REQUIRED, request)
