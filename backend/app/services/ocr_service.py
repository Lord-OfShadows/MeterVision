"""
app/services/ocr_service.py

Server-side OCR orchestration and automated reading validation.

    meter_images row  ->  download (Storage API, URL fallback)
    -> AIService pipeline (EasyOCR + digit model + quality classifier)
    -> OCR status:
         success        reading present, confidence >= OCR_LOW_CONFIDENCE
                        AND the photo classified "ok"
         low_confidence anything else that ran (uncertain, unreadable,
                        disagreeing sources, poor photo)
    -> validation vs the officer-entered value (match / mismatch /
       inconclusive / unsupported) + meter-number check
    -> store result (one row per reading; re-processing updates it)
    -> image quality fields on meter_images
    -> anomalies + review routing for mismatches / unusable photos
    -> sync_queue marked success (or failed + notification on errors)

Uncertain OCR never marks a reading wrong and never approves it: the
reading simply stays in the normal manual review queue.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from decimal import Decimal

from supabase import Client

from app.core.config import settings
from app.core.db_errors import is_unique_violation
from app.core.exceptions import (
    bad_request,
    conflict,
    internal_server_error,
    not_found,
    service_unavailable,
    validation_error,
)
from app.core.logging import get_logger
from app.ml.reading_parser import parse_reading
from app.models.enums import NotificationType, OCRStatus, UserRole, coerce_classification
from app.models.ocr import OCRResultCreate, OCRResultResponse, OCRVerification
from app.services.access_service import AccessService
from app.services.ai_service import AIService, OCRUnavailable
from app.services.audit_service import AuditService
from app.services.meter_reader_ocr import MeterReaderOCR, nine_class
from app.services.notification_service import NotificationService
from app.services.review_service import ReviewService
from app.services.storage_service import StorageError, StorageService
from app.services.validation_rules import (
    INCONCLUSIVE,
    MATCH,
    UNSUPPORTED,
    ValidationOutcome,
    check_meter_number,
    compare_with_officer,
    image_quality_finding,
    meter_number_finding,
    mismatch_finding,
)

logger = get_logger(__name__)

_IMAGE_QUALITY_FROM_CATEGORY = {
    "blur": "blur",
    "reflection": "reflection",
    "irrelevant": "irrelevant",
    "ok": "ok",
    "mismatch": "ok",  # a reading mismatch is not a photo-quality problem
}


def decide_ocr_status(reading: str | None, confidence: float | None, category: str | None) -> OCRStatus:
    if (
        reading is not None
        and confidence is not None
        and confidence >= settings.OCR_LOW_CONFIDENCE
        and category == "ok"
    ):
        return OCRStatus.SUCCESS
    return OCRStatus.LOW_CONFIDENCE


def default_ocr_engine():
    """OCR_ENGINE=meter_reader (default): new detector + reader, EasyOCR only as a
    fallback when the model files are unavailable. OCR_ENGINE=legacy: EasyOCR."""
    if settings.OCR_ENGINE == "meter_reader":
        return MeterReaderOCR(fallback_factory=lambda: AIService())
    return AIService()


class OCRService:

    def __init__(self, db: Client, ai_service: AIService | None = None):
        self.db = db
        self.ai_service = ai_service or default_ocr_engine()
        self.access = AccessService(db)
        self.storage = StorageService(db)
        self.review = ReviewService(db)
        self.notifications = NotificationService(db)
        self.audit = AuditService(db)

    # =========================================================
    # PROCESS IMAGE
    # =========================================================

    def process_image(self, user: dict, image_id: str) -> OCRResultResponse:
        started = time.perf_counter()

        image_rows = self.db.table("meter_images").select("*").eq("id", image_id).limit(1).execute()
        if not image_rows.data:
            raise not_found("Image not found.")
        image = image_rows.data[0]
        reading_id = str(image["reading_id"])
        reading = self.access.get_reading_for_user(user, reading_id)

        existing = self._get_by_reading(reading_id)
        if existing and existing["status"] == OCRStatus.VERIFIED.value:
            return self.row_to_response(existing)  # a reviewer already settled it
        if reading["reading_status"] in ("completed", "rejected"):
            if existing:
                return self.row_to_response(existing)
            raise conflict("This reading has already been reviewed.")

        try:
            image_bytes = self.storage.download(image.get("storage_path"), image.get("image_url"))
        except StorageError:
            self._mark_processing_failed(reading, "image download failed")
            raise bad_request("Unable to download the stored image.")
        if not image_bytes:
            self._mark_processing_failed(reading, "stored image is empty")
            raise bad_request("Stored image is empty.")

        try:
            if getattr(self.ai_service, "supports_verify", False):
                result = self.ai_service.process_image(image_bytes, officer_value=reading.get("reading_value"))
            else:
                result = self.ai_service.process_image(image_bytes)
        except OCRUnavailable:
            self._mark_processing_failed(reading, "OCR engine unavailable")
            raise service_unavailable("OCR engine is not available right now. Please retry later.")
        except ValueError as exc:
            self._mark_processing_failed(reading, "invalid image")
            raise validation_error(str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.error("ocr.pipeline_failed", extra={"reading_id": reading_id, "image_id": image_id}, exc_info=exc)
            self._mark_processing_failed(reading, "OCR pipeline error")
            raise internal_server_error("AI processing failed.")

        category = result.get("classification_category")
        status = decide_ocr_status(result.get("reading"), result.get("reading_confidence"), category)

        consumer = (
            self.db.table("consumers").select("meter_number").eq("id", reading["consumer_id"]).limit(1).execute()
        )
        meter_check = check_meter_number(
            result.get("serial_number"),
            result.get("serial_confidence"),
            consumer.data[0]["meter_number"] if consumer.data else None,
        )

        validation = compare_with_officer(
            result.get("reading_value"),
            status == OCRStatus.SUCCESS,
            reading.get("reading_value"),
            settings.OCR_MATCH_TOLERANCE,
            unsupported_format=not result.get("model_comparable", True) and status != OCRStatus.SUCCESS,
        )
        if result.get("verify_accepted") and validation.status in (INCONCLUSIVE, UNSUPPORTED):
            # the photo supports the officer's exact value (CTC verify of that number);
            # a failed verify never marks a reading wrong
            validation = ValidationOutcome(MATCH, difference=Decimal(0),
                                           reason="photo supports the officer's reading (verify)")
            result["verify_upgraded"] = True
        if result.get("engine") == "meter_reader":
            # 9-class label, decided after the comparison with the officer's value
            class_id, label, basis = nine_class(result, validation.status, reading.get("reading_value"))
            result.update(classification_id=class_id, classification=label, class_basis=basis)

        payload = {
            "reading_id": reading_id,
            "image_id": image_id,
            "predicted_reading": result.get("reading"),
            "confidence": result.get("reading_confidence"),
            "status": status.value,
            "model_version": result.get("model_version"),
            "classification": result.get("classification"),
            "quality_category": category,
            "meter_type": result.get("meter_type"),
            "reading_source": result.get("reading_source"),
            "validation_status": validation.status,
            "officer_reading": float(reading["reading_value"]) if reading.get("reading_value") is not None else None,
            "reading_difference": float(validation.difference) if validation.difference is not None else None,
            "meter_number_check": meter_check,
            "raw_output": self._raw_output(result),
            "processing_time_ms": int((time.perf_counter() - started) * 1000),
            "processed_at": datetime.now(timezone.utc).isoformat(),
        }
        row = self._save(reading_id, payload, existing)

        self._update_image(image_id, result, category)

        findings = [
            f for f in (
                mismatch_finding(validation, result.get("reading"), reading.get("reading_value")),
                image_quality_finding(category, result.get("classification_reasons")),
                meter_number_finding(meter_check, result.get("serial_number")),
            ) if f is not None
        ]
        if findings:
            self.review.route_for_review(reading_id, findings, detected_by="ai")

        self._mark_processing_succeeded(reading_id)
        return self.row_to_response(row)

    # =========================================================
    # RE-VALIDATE (officer value changed)
    # =========================================================

    def revalidate(self, reading: dict) -> None:
        existing = self._get_by_reading(str(reading["id"]))
        if not existing or existing["status"] == OCRStatus.VERIFIED.value:
            return

        parsed = parse_reading(existing.get("predicted_reading"))
        validation = compare_with_officer(
            parsed.value if parsed.is_valid else None,
            existing["status"] == OCRStatus.SUCCESS.value,
            reading.get("reading_value"),
            settings.OCR_MATCH_TOLERANCE,
        )
        self.db.table("ocr_results").update(
            {
                "validation_status": validation.status,
                "officer_reading": float(reading["reading_value"]),
                "reading_difference": float(validation.difference) if validation.difference is not None else None,
            }
        ).eq("id", existing["id"]).execute()

        finding = mismatch_finding(validation, existing.get("predicted_reading"), reading.get("reading_value"))
        if finding:
            self.review.route_for_review(str(reading["id"]), [finding], detected_by="ai")

    # =========================================================
    # MANUAL SAVE (admin)
    # =========================================================

    def save_result(self, request: OCRResultCreate, admin_id: str) -> OCRResultResponse:
        if request.predicted_reading is not None and not parse_reading(request.predicted_reading).is_valid:
            raise validation_error("predicted_reading is not a valid meter reading.")
        reading = self.db.table("meter_readings").select("id").eq("id", request.reading_id).limit(1).execute()
        if not reading.data:
            raise not_found("Reading not found.")

        payload = request.model_dump(mode="json")
        payload["validation_status"] = "pending"
        payload["processed_at"] = datetime.now(timezone.utc).isoformat()
        row = self._save(request.reading_id, payload, self._get_by_reading(request.reading_id))
        self.audit.log_action(admin_id, "create", "ocr_result", str(row["id"]), "OCR result saved manually",
                              {"reading_id": request.reading_id})
        return self.row_to_response(row)

    # =========================================================
    # VERIFY / CORRECT (admin, lcr)
    # =========================================================

    def verify_result(self, user: dict, ocr_id: str, request: OCRVerification) -> OCRResultResponse:
        parsed = parse_reading(request.corrected_reading)
        if not parsed.is_valid or parsed.substitutions:
            raise validation_error(
                "corrected_reading must be a meter reading: digits with an optional decimal part (max 2 decimals)."
            )

        rows = self.db.table("ocr_results").select("*").eq("id", ocr_id).limit(1).execute()
        if not rows.data:
            raise not_found("OCR result not found.")
        existing = rows.data[0]
        reading_id = str(existing["reading_id"])

        reading_rows = self.db.table("meter_readings").select("*").eq("id", reading_id).limit(1).execute()
        if not reading_rows.data:
            raise not_found("Reading not found.")
        reading = reading_rows.data[0]
        if reading["reading_status"] in ("completed", "rejected"):
            raise conflict("The reading has already been reviewed; it can no longer be corrected here.")

        now = datetime.now(timezone.utc).isoformat()
        verified_value = float(parsed.value)

        updated = (
            self.db.table("ocr_results")
            .update(
                {
                    # predicted_reading (raw machine output) is preserved
                    "verified_reading": str(parsed.value),
                    "verified_by": user["id"],
                    "verified_at": now,
                    "status": OCRStatus.VERIFIED.value,
                    "verification_remarks": request.remarks,
                    "validation_status": MATCH,
                    "officer_reading": verified_value,
                    "reading_difference": 0,
                }
            )
            .eq("id", ocr_id)
            .execute()
        )
        if not updated.data:
            raise bad_request("Unable to verify OCR.")

        old_value = float(reading["reading_value"])
        if verified_value != old_value:
            update = {
                "reading_value": verified_value,
                "original_reading_value": reading.get("original_reading_value") or old_value,
                "updated_at": now,
            }
            previous = reading.get("previous_reading")
            if previous is not None:
                units = verified_value - float(previous)
                update["units_consumed"] = units if units >= 0 else None
            changed = (
                self.db.table("meter_readings").update(update)
                .eq("id", reading_id).in_("reading_status", ["pending", "review"]).execute()
            )
            if not changed.data:
                # The reading was reviewed concurrently; report instead of hiding it.
                logger.error("ocr.verify_reading_update_failed", extra={"reading_id": reading_id})
                raise conflict("The reading was reviewed while verifying. Reload and check the result.")

        self.audit.log_action(
            user["id"], "update", "ocr_result", ocr_id, "OCR reading verified",
            {"reading_id": reading_id, "predicted": existing.get("predicted_reading"),
             "verified": str(parsed.value), "officer_value": old_value},
        )
        return self.row_to_response(updated.data[0])

    # =========================================================
    # READ
    # =========================================================

    def get_result(self, user: dict, reading_id: str) -> OCRResultResponse:
        self.access.get_reading_for_user(user, reading_id)
        row = self._get_by_reading(reading_id)
        if not row:
            raise not_found("OCR result not found.")
        return self.row_to_response(row)

    # =========================================================
    # HELPERS
    # =========================================================

    def _get_by_reading(self, reading_id: str) -> dict | None:
        response = self.db.table("ocr_results").select("*").eq("reading_id", reading_id).limit(1).execute()
        return response.data[0] if response.data else None

    def _save(self, reading_id: str, payload: dict, existing: dict | None) -> dict:
        if existing:
            response = self.db.table("ocr_results").update(payload).eq("id", existing["id"]).execute()
        else:
            try:
                response = self.db.table("ocr_results").insert(payload).execute()
            except Exception as exc:  # noqa: BLE001
                if not is_unique_violation(exc):
                    raise
                # created concurrently by another request: update it instead
                response = self.db.table("ocr_results").update(payload).eq("reading_id", reading_id).execute()
        if not response.data:
            raise bad_request("Unable to save OCR result.")
        return response.data[0]

    def _update_image(self, image_id: str, result: dict, category: str | None) -> None:
        update = {
            "crop_blur_score": result.get("crop_blur_score"),
            "glare_ratio": result.get("glare_ratio"),
            "ai_classification": result.get("classification"),
            "width": result.get("image_width"),
            "height": result.get("image_height"),
        }
        quality = _IMAGE_QUALITY_FROM_CATEGORY.get(category or "")
        if quality:
            update["image_quality"] = quality
        try:
            self.db.table("meter_images").update(update).eq("id", image_id).execute()
        except Exception as exc:  # noqa: BLE001 - OCR result already saved; report, don't hide
            logger.error("ocr.image_metadata_update_failed", extra={"image_id": image_id}, exc_info=exc)

    def _mark_processing_succeeded(self, reading_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        try:
            self.db.table("sync_queue").update(
                {"sync_status": "success", "synced_at": now, "last_attempt": now, "last_error": None}
            ).eq("reading_id", reading_id).execute()
        except Exception as exc:  # noqa: BLE001
            logger.error("sync.mark_success_failed", extra={"reading_id": reading_id}, exc_info=exc)

    def _mark_processing_failed(self, reading: dict, reason: str) -> None:
        reading_id = str(reading["id"])
        now = datetime.now(timezone.utc).isoformat()
        try:
            rows = self.db.table("sync_queue").select("id, retry_count").eq("reading_id", reading_id).limit(1).execute()
            if rows.data:
                self.db.table("sync_queue").update(
                    {
                        "sync_status": "failed",
                        "retry_count": int(rows.data[0].get("retry_count") or 0) + 1,
                        "last_attempt": now,
                        "last_error": reason,
                    }
                ).eq("id", rows.data[0]["id"]).execute()
        except Exception as exc:  # noqa: BLE001
            logger.error("sync.mark_failed_failed", extra={"reading_id": reading_id}, exc_info=exc)

        logger.warning("ocr.processing_failed", extra={"reading_id": reading_id, "reason": reason})
        self.notifications.notify_role(
            UserRole.ADMIN,
            "Reading processing failed",
            f"Automatic processing of a reading failed ({reason}). It needs attention.",
            NotificationType.SYNC,
            dedupe_key=f"processing-failed:{reading_id}",
            entity_type="meter_reading",
            entity_id=reading_id,
        )

    @staticmethod
    def _raw_output(result: dict) -> dict:
        keys = (
            "coarse_reading", "coarse_confidence", "rescan_reading", "rescan_confidence",
            "ocr_agrees", "model_result", "model_available", "model_comparable",
            "fusion_decision", "fusion_notes", "classification_id", "classification_reasons",
            "lcd_area_fraction", "crop_blur_score", "glare_ratio", "serial_number",
            "serial_confidence", "serial_source", "timestamp", "latitude", "longitude",
            "consumer_or_meter_id", "ocr_scale", "pipeline_ms",
            # new meter reader (OCR_ENGINE=meter_reader)
            "engine", "decision", "decision_reasons", "display_type", "detector_confidence",
            "variant_agreement", "complete_on_wider_crop", "quality_label", "bbox", "class_basis",
            # madhav_model: verify of the officer's value, retake advice, classifier output
            "verify", "verify_upgraded", "photo_check", "classifier",
        )
        raw = {key: result.get(key) for key in keys}
        for key, value in raw.items():
            if isinstance(value, Decimal):
                raw[key] = str(value)
        return raw

    @staticmethod
    def row_to_response(row: dict) -> OCRResultResponse:
        def num(key):
            return float(row[key]) if row.get(key) is not None else None

        return OCRResultResponse(
            id=str(row["id"]),
            reading_id=str(row["reading_id"]),
            image_id=str(row["image_id"]) if row.get("image_id") else None,
            status=row["status"],
            predicted_reading=str(row["predicted_reading"]) if row.get("predicted_reading") is not None else None,
            confidence=num("confidence"),
            reading_source=row.get("reading_source"),
            model_version=row.get("model_version"),
            classification=coerce_classification(row.get("classification")),
            quality_category=row.get("quality_category"),
            meter_type=row.get("meter_type"),
            processing_time_ms=row.get("processing_time_ms"),
            processed_at=row["processed_at"],
            validation_status=row.get("validation_status"),
            officer_reading=num("officer_reading"),
            reading_difference=num("reading_difference"),
            meter_number_check=row.get("meter_number_check"),
            verified_reading=row.get("verified_reading"),
            verified_by=str(row["verified_by"]) if row.get("verified_by") else None,
            verified_at=row.get("verified_at"),
            verification_remarks=row.get("verification_remarks"),
            raw_output=row.get("raw_output"),
        )
