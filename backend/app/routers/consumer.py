"""
app/routers/consumer.py

  POST   /consumers/          admin
  GET    /consumers/          admin, lcr (all) / officer (assigned only)
  POST   /consumers/search    admin, lcr (all) / officer (assigned only)
  GET    /consumers/{id}      admin, lcr / officer (assigned only)
  PUT    /consumers/{id}      admin
  DELETE /consumers/{id}      admin - archives (soft delete), keeps history
"""

from fastapi import APIRouter, Depends, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import require_admin, require_any_role
from app.models.consumer import (
    ConsumerCreate,
    ConsumerResponse,
    ConsumerSearchRequest,
    ConsumerUpdate,
)
from app.services.access_service import is_privileged
from app.services.consumer_service import ConsumerService

router = APIRouter(prefix="/consumers", tags=["Consumers"])


def get_consumer_service(db: Client = Depends(get_supabase)) -> ConsumerService:
    return ConsumerService(db)


@router.post("/", response_model=ConsumerResponse, status_code=201)
def create_consumer(
    request: ConsumerCreate,
    current_user: dict = Depends(require_admin),
    service: ConsumerService = Depends(get_consumer_service),
):
    return service.create_consumer(request, current_user["id"])


@router.get("/", response_model=list[ConsumerResponse])
def get_consumers(
    response: Response,
    include_archived: bool = False,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_any_role),
    service: ConsumerService = Depends(get_consumer_service),
):
    rows, total = service.get_all_consumers(
        current_user,
        paging.start,
        paging.end,
        include_archived=include_archived and is_privileged(current_user),
    )
    set_page_headers(response, paging, total)
    return rows


@router.post("/search", response_model=list[ConsumerResponse])
def search_consumers(
    request: ConsumerSearchRequest,
    response: Response,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_any_role),
    service: ConsumerService = Depends(get_consumer_service),
):
    rows, total = service.search_consumers(current_user, request, paging.start, paging.end)
    set_page_headers(response, paging, total)
    return rows


@router.get("/{consumer_id}", response_model=ConsumerResponse)
def get_consumer(
    consumer_id: str,
    current_user: dict = Depends(require_any_role),
    service: ConsumerService = Depends(get_consumer_service),
):
    return service.get_consumer(current_user, consumer_id)


@router.put("/{consumer_id}", response_model=ConsumerResponse)
def update_consumer(
    consumer_id: str,
    request: ConsumerUpdate,
    current_user: dict = Depends(require_admin),
    service: ConsumerService = Depends(get_consumer_service),
):
    return service.update_consumer(consumer_id, request, current_user["id"])


@router.delete("/{consumer_id}")
def archive_consumer(
    consumer_id: str,
    current_user: dict = Depends(require_admin),
    service: ConsumerService = Depends(get_consumer_service),
):
    return service.archive_consumer(consumer_id, current_user["id"])
