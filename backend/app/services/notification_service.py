"""
app/services/notification_service.py

In-app notifications (stored in the `notifications` table and shown by the
dashboard / app). Push delivery (FCM) is NOT implemented.

Creation is de-duplicated with (user_id, dedupe_key): retrying the event
that produced a notification (e.g. re-running OCR) never creates a second
copy. Creating notifications is a side effect of other operations; if it
fails the error is logged (`notification.create_failed`) and the main
operation is not rolled back.
"""

from __future__ import annotations

from supabase import Client

from app.core.exceptions import not_found
from app.core.logging import get_logger
from app.models.enums import NotificationType, UserRole
from app.models.notification import (
    NotificationResponse,
    NotificationUpdate,
)

logger = get_logger(__name__)


class NotificationService:

    def __init__(self, db: Client):
        self.db = db

    # =========================================================
    # READ
    # =========================================================

    def get_notifications(
        self,
        user_id: str,
        start: int = 0,
        end: int = 49,
        unread_only: bool = False,
    ) -> tuple[list[NotificationResponse], int | None]:
        query = (
            self.db.table("notifications")
            .select("*", count="exact")
            .eq("user_id", user_id)
        )
        if unread_only:
            query = query.eq("is_read", False)

        response = (
            query.order("created_at", desc=True)
            .order("id", desc=True)
            .range(start, end)
            .execute()
        )
        return (
            [self._notification_to_response(row) for row in (response.data or [])],
            response.count,
        )

    def unread_count(self, user_id: str) -> int:
        response = (
            self.db.table("notifications")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .eq("is_read", False)
            .limit(1)
            .execute()
        )
        return response.count or 0

    # =========================================================
    # MARK READ
    # =========================================================

    def mark_as_read(
        self,
        user_id: str,
        notification_id: str,
        request: NotificationUpdate,
    ) -> NotificationResponse:
        # Scoped to the caller: a user can never touch someone else's row.
        response = (
            self.db.table("notifications")
            .update({"is_read": request.is_read})
            .eq("id", notification_id)
            .eq("user_id", user_id)
            .execute()
        )
        if not response.data:
            raise not_found("Notification not found.")
        return self._notification_to_response(response.data[0])

    def mark_all_read(self, user_id: str) -> dict:
        response = (
            self.db.table("notifications")
            .update({"is_read": True})
            .eq("user_id", user_id)
            .eq("is_read", False)
            .execute()
        )
        return {
            "message": "All notifications marked as read.",
            "updated": len(response.data or []),
        }

    # =========================================================
    # CREATE (internal)
    # =========================================================

    def notify_users(
        self,
        user_ids: list[str],
        title: str,
        message: str,
        notification_type: NotificationType,
        dedupe_key: str,
        entity_type: str | None = None,
        entity_id: str | None = None,
    ) -> int:
        user_ids = sorted({uid for uid in user_ids if uid})
        if not user_ids:
            return 0

        rows = [
            {
                "user_id": uid,
                "title": title,
                "message": message,
                "notification_type": notification_type.value,
                "dedupe_key": dedupe_key,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "is_read": False,
            }
            for uid in user_ids
        ]
        try:
            response = (
                self.db.table("notifications")
                .upsert(rows, on_conflict="user_id,dedupe_key", ignore_duplicates=True)
                .execute()
            )
            return len(response.data or [])
        except Exception as exc:  # noqa: BLE001 - side effect; logged, see docstring
            logger.error(
                "notification.create_failed",
                extra={"dedupe_key": dedupe_key, "recipients": len(user_ids)},
                exc_info=exc,
            )
            return 0

    def notify_role(
        self,
        role: UserRole,
        title: str,
        message: str,
        notification_type: NotificationType,
        dedupe_key: str,
        entity_type: str | None = None,
        entity_id: str | None = None,
    ) -> int:
        try:
            users = (
                self.db.table("users")
                .select("id")
                .eq("role", role.value)
                .eq("is_active", True)
                .execute()
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("notification.recipient_lookup_failed", extra={"role": role.value}, exc_info=exc)
            return 0

        return self.notify_users(
            [str(row["id"]) for row in (users.data or [])],
            title,
            message,
            notification_type,
            dedupe_key,
            entity_type,
            entity_id,
        )

    # =========================================================
    # HELPER
    # =========================================================

    def _notification_to_response(self, notification: dict) -> NotificationResponse:
        return NotificationResponse(
            id=str(notification["id"]),
            title=notification["title"],
            message=notification["message"],
            notification_type=notification.get("notification_type") or NotificationType.SYSTEM.value,
            is_read=bool(notification.get("is_read")),
            created_at=notification["created_at"],
            entity_type=notification.get("entity_type"),
            entity_id=(str(notification["entity_id"]) if notification.get("entity_id") else None),
        )
