from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.models.enums import NotificationType


class NotificationResponse(BaseModel):
    id: str
    title: str
    message: str
    notification_type: NotificationType
    is_read: bool
    created_at: datetime
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None


class NotificationUpdate(BaseModel):
    is_read: bool = True


class UnreadCountResponse(BaseModel):
    unread: int
