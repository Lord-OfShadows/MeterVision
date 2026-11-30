"""
app/routers/sync.py

  POST /sync/                        officer (assigned consumer)
  POST /sync/bulk                    officer - per-item results, not one transaction
  GET  /sync/pending                 admin, lcr (all) / officer (own)
  POST /sync/retry-failed            admin
  POST /sync/mark-synced/{sync_id}   admin
  POST /sync/mark-failed/{sync_id}   admin
"""

from fastapi import APIRouter, Depends, Header, Query, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import OFFICER, require_admin, require_any_role, require_role
from app.models.sync import BulkSyncRequest, SyncQueueResponse, SyncRequest
from app.services.sync_service import SyncService

router = APIRouter(prefix="/sync", tags=["Sync"])


def get_sync_service(db: Client = Depends(get_supabase)) -> SyncService:
    return SyncService(db)


def _device(query_device: str | None, header_device: str | None) -> str | None:
    value = query_device or header_device
    return value[:100] if value else None


@router.post("/", response_model=SyncQueueResponse)
def sync_reading(
    request: SyncRequest,
    device_id: str | None = Query(None, max_length=100),
    x_device_id: str | None = Header(None, max_length=100),
    current_user: dict = Depends(require_role(OFFICER)),
    service: SyncService = Depends(get_sync_service),
):
    return service.sync_reading(request, current_user, _device(device_id, x_device_id))


@router.post("/bulk", response_model=list[SyncQueueResponse])
def bulk_sync(
    request: BulkSyncRequest,
    device_id: str | None = Query(None, max_length=100),
    x_device_id: str | None = Header(None, max_length=100),
    current_user: dict = Depends(require_role(OFFICER)),
    service: SyncService = Depends(get_sync_service),
):
    return service.bulk_sync(request, current_user, _device(device_id, x_device_id))


@router.get("/pending", response_model=list[SyncQueueResponse])
def pending_sync(
    response: Response,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_any_role),
    service: SyncService = Depends(get_sync_service),
):
    rows, total = service.get_pending_sync(current_user, paging.start, paging.end)
    set_page_headers(response, paging, total)
    return rows


@router.post("/retry-failed", response_model=list[SyncQueueResponse])
def retry_failed_sync(
    current_user: dict = Depends(require_admin),
    service: SyncService = Depends(get_sync_service),
):
    return service.retry_failed_sync(current_user)


@router.post("/mark-synced/{sync_id}", response_model=SyncQueueResponse)
def mark_synced(
    sync_id: str,
    current_user: dict = Depends(require_admin),
    service: SyncService = Depends(get_sync_service),
):
    return service.mark_synced(sync_id, current_user["id"])


@router.post("/mark-failed/{sync_id}", response_model=SyncQueueResponse)
def mark_failed(
    sync_id: str,
    current_user: dict = Depends(require_admin),
    service: SyncService = Depends(get_sync_service),
):
    return service.mark_failed(sync_id, current_user["id"])
