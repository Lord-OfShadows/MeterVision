"""
app/routers/readings.py

  POST /readings/create             officer (assigned consumer), admin
  GET  /readings/                   admin, lcr (all) / officer (own)
  GET  /readings/{id}               admin, lcr / officer (own)
  GET  /readings/{id}/details       admin, lcr / officer (own)
  PUT  /readings/{id}               admin / officer (own, pending only)
  POST /readings/{id}/approve       admin, lcr
  POST /readings/{id}/reject        admin, lcr
  POST /readings/bulk-assign        admin
  GET  /readings/{id}/units         admin, lcr / officer (own)
  GET  /readings/{id}/anomaly       admin, lcr / officer (own)
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Response, status
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import (
    ADMIN,
    OFFICER,
    require_admin,
    require_admin_or_lcr,
    require_any_role,
    require_role,
)
from app.models.enums import ReadingStatus
from app.models.reading import (
    BulkAssignment,
    ReadingApproval,
    ReadingCreate,
    ReadingDetailResponse,
    ReadingFilter,
    ReadingResponse,
    ReadingUpdate,
)
from app.services.reading_service import ReadingService

router = APIRouter(prefix="/readings", tags=["Readings"])


def get_reading_service(db: Client = Depends(get_supabase)) -> ReadingService:
    return ReadingService(db)


@router.post("/create", status_code=status.HTTP_201_CREATED, response_model=ReadingResponse)
def create_reading(
    request: ReadingCreate,
    response: Response,
    current_user: dict = Depends(require_role(OFFICER, ADMIN)),
    service: ReadingService = Depends(get_reading_service),
):
    reading, outcome, _ = service.create_reading(current_user, request)
    if outcome == "duplicate":
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return reading


@router.get("/", response_model=list[ReadingResponse])
def list_readings(
    response: Response,
    status: ReadingStatus | None = None,
    officer_id: str | None = None,
    consumer_id: str | None = None,
    subdivision: str | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_any_role),
    service: ReadingService = Depends(get_reading_service),
):
    filters = ReadingFilter(
        status=status,
        officer_id=officer_id,
        consumer_id=consumer_id,
        subdivision=subdivision,
        from_date=from_date,
        to_date=to_date,
    )
    rows, total = service.list_readings(current_user, filters, paging.start, paging.end)
    set_page_headers(response, paging, total)
    return rows


# Static paths are declared before /{reading_id} so they are never shadowed.
@router.post("/bulk-assign", response_model=list[ReadingResponse])
def bulk_assign(
    request: BulkAssignment,
    current_user: dict = Depends(require_admin),
    service: ReadingService = Depends(get_reading_service),
):
    return service.bulk_assign(current_user["id"], request)


@router.get("/{reading_id}", response_model=ReadingResponse)
def get_reading(
    reading_id: str,
    current_user: dict = Depends(require_any_role),
    service: ReadingService = Depends(get_reading_service),
):
    return service.get_reading(current_user, reading_id)


@router.get("/{reading_id}/details", response_model=ReadingDetailResponse)
def get_reading_details(
    reading_id: str,
    current_user: dict = Depends(require_any_role),
    service: ReadingService = Depends(get_reading_service),
):
    return service.get_reading_details(current_user, reading_id)


@router.put("/{reading_id}", response_model=ReadingResponse)
def update_reading(
    reading_id: str,
    request: ReadingUpdate,
    current_user: dict = Depends(require_role(ADMIN, OFFICER)),
    service: ReadingService = Depends(get_reading_service),
):
    return service.update_reading(current_user, reading_id, request)


@router.post("/{reading_id}/approve", response_model=ReadingResponse)
def approve_reading(
    reading_id: str,
    request: ReadingApproval,
    current_user: dict = Depends(require_admin_or_lcr),
    service: ReadingService = Depends(get_reading_service),
):
    return service.approve_reading(current_user, reading_id, request)


@router.post("/{reading_id}/reject", response_model=ReadingResponse)
def reject_reading(
    reading_id: str,
    request: ReadingApproval,
    current_user: dict = Depends(require_admin_or_lcr),
    service: ReadingService = Depends(get_reading_service),
):
    return service.reject_reading(current_user, reading_id, request)


@router.get("/{reading_id}/units")
def calculate_units(
    reading_id: str,
    current_user: dict = Depends(require_any_role),
    service: ReadingService = Depends(get_reading_service),
):
    return service.calculate_units(current_user, reading_id)


@router.get("/{reading_id}/anomaly")
def detect_anomaly(
    reading_id: str,
    current_user: dict = Depends(require_any_role),
    service: ReadingService = Depends(get_reading_service),
):
    return service.detect_anomaly(current_user, reading_id)
