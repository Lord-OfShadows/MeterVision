"""
app/services/meter_reader_service.py

Reads a meter photo with the detector + digit-reader pipeline
(app.ml.meter_reader). The router only parses the request; this service
validates the upload, runs inference and shapes the response.

  * models are loaded once per process (MeterReaderModels, preloaded at startup)
  * if the models are missing or failed to load, requests get 503 - never a fake reading
  * the photo is processed in memory and is NOT stored
  * nothing about the consumer (account / meter id, metadata) is logged
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass

from fastapi import UploadFile

from app.core.config import settings
from app.core.exceptions import bad_request, service_unavailable, unsupported_media_type, validation_error
from app.core.logging import get_logger, request_id_var
from app.models.ml import MeterReadResponse, MeterReadResult
from app.services.image_service import inspect_image, read_bounded

logger = get_logger(__name__)

MAX_METADATA_CHARS = 2000


@dataclass
class MeterReaderStatus:
    state: str = "not_loaded"   # not_loaded | loaded | failed | disabled
    model_version: str | None = None
    error: str | None = None


class MeterReaderModels:
    """Process-wide holder for the inference pipeline."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pipeline = None
        self.status = MeterReaderStatus(state="disabled" if not settings.METER_READER_ENABLED else "not_loaded")

    def load(self):
        if not settings.METER_READER_ENABLED:
            self.status = MeterReaderStatus(state="disabled")
            return None
        if self._pipeline is not None:
            return self._pipeline
        with self._lock:
            if self._pipeline is None:
                try:
                    from app.ml.meter_reader.pipeline import MeterReadingPipeline, load_config

                    pipe = MeterReadingPipeline(load_config(settings.METER_READER_DIR or None))
                    self._pipeline = pipe
                    self.status = MeterReaderStatus(state="loaded", model_version=pipe.model_version)
                    logger.info("ml.meter_reader_loaded", extra={"model_version": pipe.model_version})
                except Exception as exc:  # noqa: BLE001 - ModelUnavailable, import errors, ...
                    self.status = MeterReaderStatus(state="failed", error=type(exc).__name__)
                    logger.error("ml.meter_reader_load_failed", extra={"error": type(exc).__name__})
        return self._pipeline

    def preload(self) -> None:
        self.load()

    def set_pipeline(self, pipeline) -> None:   # tests
        self._pipeline = pipeline
        self.status = MeterReaderStatus(state="loaded" if pipeline else "failed",
                                        model_version=getattr(pipeline, "model_version", None))


meter_reader_models = MeterReaderModels()


class MeterReaderService:

    def __init__(self, models: MeterReaderModels = meter_reader_models):
        self.models = models

    def read_meter(self, upload: UploadFile, meter_id: str | None = None, account_id: str | None = None,
                   metadata: str | None = None) -> MeterReadResponse:
        declared = (upload.content_type or "").lower()
        if declared not in {t.lower() for t in settings.ALLOWED_IMAGE_TYPES}:
            raise unsupported_media_type("Unsupported image format. Use JPEG, PNG, or WEBP.")
        if metadata is not None:
            if len(metadata) > MAX_METADATA_CHARS:
                raise validation_error("metadata is too long.")
            try:
                json.loads(metadata)
            except ValueError:
                raise validation_error("metadata must be a JSON object string.")

        data = read_bounded(upload, settings.max_image_bytes)
        if not data:
            raise bad_request("Uploaded image is empty.")
        inspect_image(data)   # real decode + format allow-list (raises 413 / 415 / 422)

        pipeline = self.models.load()
        if pipeline is None:
            raise service_unavailable("Meter reading model is unavailable. Enter the reading manually.")

        result = pipeline.predict_meter(data)
        # Metadata and identifiers are accepted for correlation only: they are not
        # used by the model, not stored and not logged.
        logger.info("ml.read_meter", extra={
            "decision": result["decision"], "display_detected": result["display_detected"],
            "display_type": result["display_type"], "reasons": result["reasons"][:5],
            "ms": result["processing_ms"], "model_version": result["model_version"],
            "retake": (result.get("photo_check") or {}).get("retake"),
        })
        return MeterReadResponse(request_id=request_id_var.get(), meter_id=meter_id, account_id=account_id,
                                 result=MeterReadResult(**{k: v for k, v in result.items() if k in MeterReadResult.model_fields}))
