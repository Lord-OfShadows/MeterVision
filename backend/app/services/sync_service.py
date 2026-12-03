"""
app/services/sync_service.py

Offline-first synchronisation.

Device flow (per reading, see the Flutter SyncRepository):
  1. POST /sync/ (or /sync/bulk) with a client_reading_id generated at
     capture time and reused on every retry
  2. POST /images/upload with the returned reading_id
  3. POST /ocr/process/{image_id}
The sync_queue row created in step 1 stays 'pending' until step 3 marks it
'success' (or 'failed' if processing fails).

Idempotency is decided atomically in the database (mv_ingest_reading, a
unique index on meter_readings.client_reading_id). A retry with identical
data returns "duplicate" and the existing ids; reuse of an id with
different data returns "conflict" and never overwrites the server copy.

/sync/bulk processes items independently and returns one result per item.
It is NOT a single transaction: earlier items stay stored if a later item
fails, which is the desired behaviour for an offline queue.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException
from supabase import Client

from app.core.config import settings
from app.core.exceptions import bad_request, not_found
from app.core.logging import get_logger
from app.models.reading import ReadingCreate
from app.models.sync import BulkSyncRequest, OfflineReading, SyncQueueResponse, SyncRequest
from app.services.access_service import is_officer
from app.services.audit_service import AuditService
from app.services.reading_service import ReadingService

logger = get_logger(__name__)


class SyncService:

    def __init__(self, db: Client):
        self.db = db
        self.readings = ReadingService(db)
        self.audit = AuditService(db)

    # =========================================================
    # INGEST
    # =========================================================

    def sync_reading(self, request: SyncRequest, user: dict, device_id: str | None = None) -> SyncQueueResponse:
        result = self._sync_one(request.reading, user, device_id)
        if result.result == "failed":
            # Single-item endpoint keeps HTTP semantics for failures.
            raise bad_request(result.error or "Sync failed.")
        if result.result == "conflict":
            from app.core.exceptions import conflict

            raise conflict(result.error or "client_reading_id conflict")
        return result

    def bulk_sync(self, request: BulkSyncRequest, user: dict, device_id: str | None = None) -> list[SyncQueueResponse]:
        if len(request.readings) > settings.MAX_SYNC_BATCH_SIZE:
            raise bad_request(f"At most {settings.MAX_SYNC_BATCH_SIZE} readings per batch.")
        return [self._sync_one(item, user, device_id) for item in request.readings]

    def _sync_one(self, item: OfflineReading, user: dict, device_id: str | None) -> SyncQueueResponse:
        client_id = str(item.client_reading_id)
        try:
            create = ReadingCreate(
                consumer_id=item.consumer_id,
                reading_value=item.reading_value,
                latitude=item.latitude,
                longitude=item.longitude,
                captured_at=item.captured_at,
                client_reading_id=item.client_reading_id,
                ai_feedback=item.ai_feedback,
            )
            reading, outcome, sync_id = self.readings.create_reading(
                user, create, device_id=device_id, track_sync=True
            )
        except HTTPException as exc:
            message = exc.detail.get("message") if isinstance(exc.detail, dict) else str(exc.detail)
            kind = "conflict" if exc.status_code == 409 else "failed"
            logger.info(
                "sync.item_rejected",
                extra={"client_reading_id": client_id, "status_code": exc.status_code, "result": kind},
            )
            return SyncQueueResponse(
                client_reading_id=client_id,
                device_id=device_id,
                result=kind,
                retryable=exc.status_code >= 500 or exc.status_code == 503,
                error=message,
            )
        except Exception as exc:  # noqa: BLE001 - one bad item must not abort the batch
            logger.error("sync.item_error", extra={"client_reading_id": client_id}, exc_info=exc)
            return SyncQueueResponse(
                client_reading_id=client_id, device_id=device_id,
                result="failed", retryable=True, error="Server error; retry later.",
            )

        row = self._get_sync_row(reading.id)
        base = self._sync_to_response(row) if row else SyncQueueResponse(reading_id=reading.id, device_id=device_id)
        base.client_reading_id = client_id
        base.reading_id = reading.id
        base.result = outcome
        base.reading_status = reading.status.value if hasattr(reading.status, "value") else str(reading.status)
        return base

    # =========================================================
    # QUEUE INSPECTION / ADMIN ACTIONS
    # =========================================================

    def get_pending_sync(self, user: dict, start: int, end: int) -> tuple[list[SyncQueueResponse], int | None]:
        if is_officer(user):
            query = (
                self.db.table("sync_queue")
                .select("*, meter_readings!inner(officer_id)", count="exact")
                .eq("meter_readings.officer_id", user["id"])
            )
        else:
            query = self.db.table("sync_queue").select("*", count="exact")

        response = (
            query.in_("sync_status", ["pending", "failed"])
            .order("created_at", desc=False)
            .order("id")
            .range(start, end)
            .execute()
        )
        return [self._sync_to_response(row) for row in (response.data or [])], response.count

    def retry_failed_sync(self, admin: dict, limit: int = 10) -> list[SyncQueueResponse]:
        """Re-run OCR for failed items that still have retry budget."""
        from app.services.ocr_service import OCRService

        response = (
            self.db.table("sync_queue").select("*")
            .eq("sync_status", "failed")
            .lt("retry_count", settings.MAX_SYNC_RETRIES)
            .order("last_attempt", desc=False)
            .limit(limit)
            .execute()
        )
        ocr = OCRService(self.db)
        results = []
        for row in response.data or []:
            image = (
                self.db.table("meter_images").select("id").eq("reading_id", row["reading_id"])
                .order("uploaded_at", desc=True).limit(1).execute()
            )
            if not image.data:
                self._update(row["id"], {"last_error": "no photo uploaded yet",
                                         "last_attempt": datetime.now(timezone.utc).isoformat()})
            else:
                try:
                    ocr.process_image(admin, str(image.data[0]["id"]))
                except HTTPException as exc:
                    logger.info("sync.retry_failed_again", extra={"sync_id": str(row["id"]), "status_code": exc.status_code})
            refreshed = self._get_sync_row(str(row["reading_id"]))
            if refreshed:
                results.append(self._sync_to_response(refreshed))

        self.audit.log_action(admin["id"], "sync", "sync_queue", None, "Retried failed sync items",
                              {"attempted": len(response.data or [])})
        return results

    def mark_synced(self, sync_id: str, admin_id: str) -> SyncQueueResponse:
        now = datetime.now(timezone.utc).isoformat()
        row = self._update(sync_id, {"sync_status": "success", "synced_at": now, "last_attempt": now, "last_error": None})
        self.audit.log_action(admin_id, "update", "sync_queue", sync_id, "Sync item manually marked success")
        return self._sync_to_response(row)

    def mark_failed(self, sync_id: str, admin_id: str, reason: str | None = None) -> SyncQueueResponse:
        current = self._get(sync_id)
        row = self._update(
            sync_id,
            {
                "sync_status": "failed",
                "retry_count": int(current.get("retry_count") or 0) + 1,
                "last_attempt": datetime.now(timezone.utc).isoformat(),
                "last_error": reason or "marked failed by administrator",
            },
        )
        self.audit.log_action(admin_id, "update", "sync_queue", sync_id, "Sync item manually marked failed")
        return self._sync_to_response(row)

    # =========================================================
    # HELPERS
    # =========================================================

    def _get(self, sync_id: str) -> dict:
        response = self.db.table("sync_queue").select("*").eq("id", sync_id).limit(1).execute()
        if not response.data:
            raise not_found("Sync record not found.")
        return response.data[0]

    def _get_sync_row(self, reading_id: str) -> dict | None:
        response = self.db.table("sync_queue").select("*").eq("reading_id", reading_id).limit(1).execute()
        return response.data[0] if response.data else None

    def _update(self, sync_id: str, data: dict) -> dict:
        response = self.db.table("sync_queue").update(data).eq("id", sync_id).execute()
        if not response.data:
            raise not_found("Sync record not found.")
        return response.data[0]

    @staticmethod
    def _sync_to_response(row: dict) -> SyncQueueResponse:
        return SyncQueueResponse(
            id=str(row["id"]),
            device_id=row.get("device_id"),
            reading_id=str(row["reading_id"]),
            client_reading_id=str(row["client_reading_id"]) if row.get("client_reading_id") else None,
            status=row.get("sync_status"),
            retry_count=int(row.get("retry_count") or 0),
            last_error=row.get("last_error"),
            created_at=row.get("created_at"),
        )
