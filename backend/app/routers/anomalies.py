"""
app/routers/anomalies.py   (admin, lcr)
"""

from fastapi import APIRouter, Depends, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import require_admin_or_lcr
from app.models.anomaly import AnomalyCreate, AnomalyResponse, AnomalyUpdate
from app.models.enums import AnomalyStatus
from app.services.anomaly_service import AnomalyService

router = APIRouter(prefix="/anomalies", tags=["Anomalies"])


def get_anomaly_service(db: Client = Depends(get_supabase)) -> AnomalyService:
    return AnomalyService(db)


@router.post("/", response_model=AnomalyResponse, status_code=201)
def create_anomaly(
    request: AnomalyCreate,
    current_user: dict = Depends(require_admin_or_lcr),
    service: AnomalyService = Depends(get_anomaly_service),
):
    return service.create_anomaly(request, current_user["id"])


@router.get("/", response_model=list[AnomalyResponse])
def list_anomalies(
    response: Response,
    status: AnomalyStatus | None = None,
    severity: str | None = None,
    reading_id: str | None = None,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_admin_or_lcr),
    service: AnomalyService = Depends(get_anomaly_service),
):
    rows, total = service.list_anomalies(
        paging.start, paging.end, status.value if status else None, severity, reading_id
    )
    set_page_headers(response, paging, total)
    return rows


@router.get("/{anomaly_id}", response_model=AnomalyResponse)
def get_anomaly(
    anomaly_id: str,
    current_user: dict = Depends(require_admin_or_lcr),
    service: AnomalyService = Depends(get_anomaly_service),
):
    return service.get_anomaly(anomaly_id)


@router.put("/{anomaly_id}", response_model=AnomalyResponse)
def update_anomaly(
    anomaly_id: str,
    request: AnomalyUpdate,
    current_user: dict = Depends(require_admin_or_lcr),
    service: AnomalyService = Depends(get_anomaly_service),
):
    return service.update_anomaly(anomaly_id, request, current_user["id"])
