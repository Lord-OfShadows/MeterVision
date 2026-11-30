"""
app/services/image_service.py

Meter-photo upload, retrieval and deletion.

Upload:
    access check (officer owns the reading)  ->  bounded read (MAX_IMAGE_SIZE_MB)
    -> declared type allow-list -> real decode (Pillow) -> format allow-list
    -> de-duplicate by SHA-256 -> full-photo sharpness -> Storage -> DB row
If the DB insert fails after the object was stored, the object is removed
again (compensating action). OCR runs separately via POST /ocr/process.

Delete (admin): DB row first, then the storage object. If the object
delete fails the row is already gone and the orphaned path is logged at
ERROR level for cleanup; the reverse order could leave a row pointing at a
missing file.
"""

from __future__ import annotations

import hashlib
import io
from uuid import uuid4

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError
from supabase import Client

from app.core.config import settings
from app.core.exceptions import (
    bad_request,
    conflict,
    internal_server_error,
    not_found,
    payload_too_large,
    unsupported_media_type,
    validation_error,
)
from app.core.logging import get_logger
from app.models.enums import coerce_classification
from app.models.image import ImageResponse, ImageUploadRequest, ImageUploadResponse
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.blur_service import BlurService
from app.services.storage_service import StorageError, StorageService

logger = get_logger(__name__)

_FORMATS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}
_CHUNK = 1024 * 1024

# Pillow decompression-bomb guard (~50 MP is far above any phone camera).
Image.MAX_IMAGE_PIXELS = 50_000_000


def read_bounded(upload: UploadFile, limit: int) -> bytes:
    """Read at most limit+1 bytes; raise 413 if the file is larger."""
    declared = getattr(upload, "size", None)
    if declared is not None and declared > limit:
        raise payload_too_large(f"Image exceeds {settings.MAX_IMAGE_SIZE_MB} MB.")

    buffer = bytearray()
    while True:
        chunk = upload.file.read(_CHUNK)
        if not chunk:
            break
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise payload_too_large(f"Image exceeds {settings.MAX_IMAGE_SIZE_MB} MB.")
    return bytes(buffer)


def inspect_image(data: bytes) -> tuple[str, str, int, int]:
    """Decode for real. Returns (mime, extension, width, height) or raises."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            fmt = image.format
            width, height = image.size
            image.load()
    except Image.DecompressionBombError:
        raise payload_too_large("Image resolution is too large.")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise validation_error("The uploaded file is not a valid image.")

    if fmt not in _FORMATS:
        raise unsupported_media_type("Unsupported image format. Use JPEG, PNG, or WEBP.")
    mime, ext = _FORMATS[fmt]
    return mime, ext, width, height


class ImageService:

    def __init__(self, db: Client):
        self.db = db
        self.blur_service = BlurService()
        self.storage = StorageService(db)
        self.access = AccessService(db)
        self.audit = AuditService(db)

    # =========================================================
    # UPLOAD
    # =========================================================

    def upload_image(
        self,
        user: dict,
        request: ImageUploadRequest,
        image_file: UploadFile,
    ) -> ImageUploadResponse:
        reading = self.access.get_reading_for_user(user, request.reading_id)
        if reading["reading_status"] in ("completed", "rejected"):
            raise conflict("Photos cannot be added to a reading that has already been reviewed.")

        declared_type = (image_file.content_type or "").lower()
        if declared_type not in {t.lower() for t in settings.ALLOWED_IMAGE_TYPES}:
            raise unsupported_media_type("Unsupported image format. Use JPEG, PNG, or WEBP.")

        image_bytes = read_bounded(image_file, settings.max_image_bytes)
        if not image_bytes:
            raise bad_request("Uploaded image is empty.")

        mime, ext, width, height = inspect_image(image_bytes)
        digest = hashlib.sha256(image_bytes).hexdigest()

        existing = (
            self.db.table("meter_images")
            .select("*")
            .eq("reading_id", request.reading_id)
            .eq("content_sha256", digest)
            .limit(1)
            .execute()
        )
        if existing.data:
            row = existing.data[0]
            return self._upload_response(row, duplicate=True)

        blur_score = self.blur_service.calculate_blur_score(image_bytes)
        if blur_score is None:
            raise validation_error("The uploaded file could not be decoded.")
        image_quality = self.blur_service.classify_quality(blur_score)

        path = f"readings/{request.reading_id}/{uuid4().hex}.{ext}"
        try:
            image_url = self.storage.upload(path, image_bytes, mime)
        except StorageError:
            raise internal_server_error("Unable to store the image. Please retry.")

        try:
            response = (
                self.db.table("meter_images")
                .insert(
                    {
                        "reading_id": request.reading_id,
                        "image_url": image_url,
                        "storage_path": path,
                        "blur_score": blur_score,
                        "image_quality": image_quality,
                        "ai_classification": None,
                        "content_sha256": digest,
                        "width": width,
                        "height": height,
                    }
                )
                .execute()
            )
            if not response.data:
                raise RuntimeError("insert returned no row")
        except Exception as exc:  # noqa: BLE001 - compensate, then report
            logger.error("image.db_insert_failed", extra={"path": path}, exc_info=exc)
            try:
                self.storage.remove(path)
            except StorageError:
                logger.error("image.orphaned_object", extra={"path": path})
            raise internal_server_error("Unable to save the image record. Please retry.")

        return self._upload_response(response.data[0], duplicate=False)

    # =========================================================
    # READ
    # =========================================================

    def get_image(self, user: dict, image_id: str) -> ImageResponse:
        row = self._get_row(image_id)
        self.access.get_reading_for_user(user, str(row["reading_id"]))
        return self._image_to_response(row)

    def list_images(
        self,
        quality: str | None,
        start: int,
        end: int,
    ) -> tuple[list[ImageResponse], int | None]:
        query = self.db.table("meter_images").select("*", count="exact")
        if quality:
            query = query.eq("image_quality", quality)
        response = (
            query.order("uploaded_at", desc=True)
            .order("id")
            .range(start, end)
            .execute()
        )
        return [self._image_to_response(row) for row in (response.data or [])], response.count

    # =========================================================
    # DELETE (admin)
    # =========================================================

    def delete_image(self, image_id: str, admin_id: str) -> dict:
        row = self._get_row(image_id)

        reading = (
            self.db.table("meter_readings")
            .select("reading_status")
            .eq("id", row["reading_id"])
            .limit(1)
            .execute()
        )
        if reading.data and reading.data[0]["reading_status"] == "completed":
            raise conflict("Photos of approved readings are billing evidence and cannot be deleted.")

        path = row.get("storage_path") or self.storage.path_from_public_url(row.get("image_url"))

        self.db.table("ocr_results").update({"image_id": None}).eq("image_id", image_id).execute()
        deleted = self.db.table("meter_images").delete().eq("id", image_id).execute()
        if not deleted.data:
            raise not_found("Image not found.")

        storage_removed: bool | None = None
        if path:
            try:
                storage_removed = self.storage.remove(path)
            except StorageError:
                storage_removed = False
                logger.error("image.orphaned_object", extra={"path": path, "image_id": image_id})
        else:
            logger.error("image.unknown_storage_path", extra={"image_id": image_id})

        self.audit.log_action(
            admin_id, "delete", "meter_image", image_id, "Meter image deleted",
            {"reading_id": str(row["reading_id"]), "storage_path": path, "storage_removed": storage_removed},
        )
        return {
            "message": "Image deleted successfully.",
            "storage_object_removed": bool(storage_removed),
        }

    # =========================================================
    # HELPERS
    # =========================================================

    def _get_row(self, image_id: str) -> dict:
        response = self.db.table("meter_images").select("*").eq("id", image_id).limit(1).execute()
        if not response.data:
            raise not_found("Image not found.")
        return response.data[0]

    def _upload_response(self, row: dict, duplicate: bool) -> ImageUploadResponse:
        return ImageUploadResponse(
            image_id=str(row["id"]),
            image_url=self.storage.display_url(row.get("storage_path"), row["image_url"]),
            blur_score=row.get("blur_score"),
            quality=row.get("image_quality") or "ok",
            classification=coerce_classification(row.get("ai_classification")),
            duplicate=duplicate,
        )

    def _image_to_response(self, image: dict) -> ImageResponse:
        return ImageResponse(
            id=str(image["id"]),
            reading_id=str(image["reading_id"]),
            image_url=self.storage.display_url(image.get("storage_path"), image["image_url"]),
            quality=image.get("image_quality") or "ok",
            classification=coerce_classification(image.get("ai_classification")),
            blur_score=image.get("blur_score"),
            crop_blur_score=image.get("crop_blur_score"),
            glare_ratio=image.get("glare_ratio"),
            width=image.get("width"),
            height=image.get("height"),
            uploaded_at=image["uploaded_at"],
        )
