"""
app/routers/notifications.py  (every authenticated user, own rows only)

Static paths (/read-all, /unread-count) are registered BEFORE the dynamic
/{notification_id} route; otherwise "read-all" would be captured as a
notification id (that was the cause of the earlier 422).
"""

from fastapi import APIRouter, Depends, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import get_current_user
from app.models.notification import NotificationResponse, NotificationUpdate, UnreadCountResponse
from app.services.notification_service import NotificationService

router = APIRouter(prefix="/notifications", tags=["Notifications"])


def get_notification_service(db: Client = Depends(get_supabase)) -> NotificationService:
    return NotificationService(db)


@router.get("/", response_model=list[NotificationResponse])
def get_notifications(
    response: Response,
    unread_only: bool = False,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
):
    rows, total = service.get_notifications(current_user["id"], paging.start, paging.end, unread_only)
    set_page_headers(response, paging, total)
    return rows


@router.get("/unread-count", response_model=UnreadCountResponse)
def unread_count(
    current_user: dict = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
):
    return UnreadCountResponse(unread=service.unread_count(current_user["id"]))


@router.put("/read-all")
def mark_all_read(
    current_user: dict = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
):
    return service.mark_all_read(current_user["id"])


@router.put("/{notification_id}", response_model=NotificationResponse)
def mark_read(
    notification_id: str,
    request: NotificationUpdate | None = None,
    current_user: dict = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
):
    return service.mark_as_read(current_user["id"], notification_id, request or NotificationUpdate())
