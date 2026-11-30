"""
app/services/ai_service.py

Meter-photo AI pipeline:

  decode + EXIF orientation
      -> (optional) downscale copy for the whole-image EasyOCR pass
      -> reading-region guess (coordinates mapped back to full resolution)
      -> digit-focused EasyOCR rescan on the full-resolution crop
      -> trained digit model on the full-resolution crop (optional)
      -> fusion of the candidates (app.ml.fusion)
      -> sharpness / glare / meter-type on the full-resolution crop
      -> 9-class image classification
      -> serial number + watermark parsing

Models are loaded once per process (ModelRegistry). EasyOCR is REQUIRED
for OCR; if it cannot be loaded, OCR requests fail with 503. The digit
model is OPTIONAL; if it is missing or broken the pipeline runs on EasyOCR
alone and reports model_status accordingly.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass


from app.core.config import settings
from app.core.logging import get_logger
from app.ml.fusion import fuse_readings
from app.ml.meter_core import (
    MIN_READING_CONFIDENCE,
    MIN_SERIAL_CONFIDENCE,
    WATERMARK_BAND_FRACTION,
    classify_image,
    compute_blur_score,
    compute_glare_ratio,
    detect_meter_type,
    downscale,
    find_serial_number,
    guess_reading,
    load_image,
    padded_crop,
    parse_watermark,
    readings_agree,
    rescan_candidate,
    run_ocr,
    scale_detections,
)

logger = get_logger(__name__)

MODEL_VERSION = "digit-reader-v1"


class OCRUnavailable(RuntimeError):
    """EasyOCR (required) could not be loaded."""


# =====================================================================
# Model registry (one instance per process)
# =====================================================================

@dataclass
class ModelStatus:
    easyocr: str = "not_loaded"      # not_loaded | loaded | failed
    digit_model: str = "not_loaded"  # not_loaded | loaded | missing_or_failed
    easyocr_error: str | None = None


class ModelRegistry:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ocr_reader = None
        self._digit_model = None
        self._digit_attempted = False
        self.status = ModelStatus()

    def get_ocr_reader(self):
        if self._ocr_reader is not None:
            return self._ocr_reader
        with self._lock:
            if self._ocr_reader is None:
                try:
                    import easyocr  # heavy import, keep lazy

                    self._ocr_reader = easyocr.Reader(["en"], gpu=False)
                    self.status.easyocr = "loaded"
                    self.status.easyocr_error = None
                    logger.info("ml.easyocr_loaded")
                except Exception as exc:  # noqa: BLE001
                    self.status.easyocr = "failed"
                    self.status.easyocr_error = type(exc).__name__
                    logger.error("ml.easyocr_load_failed", exc_info=exc)
                    raise OCRUnavailable("OCR engine is unavailable") from exc
        return self._ocr_reader

    def get_digit_model(self):
        if self._digit_attempted:
            return self._digit_model
        with self._lock:
            if not self._digit_attempted:
                try:
                    from app.ml.digit_model import load_digit_model

                    self._digit_model = load_digit_model()
                except Exception as exc:  # noqa: BLE001 - e.g. torch import failure
                    logger.error("ml.digit_model_import_failed", exc_info=exc)
                    self._digit_model = None
                self.status.digit_model = "loaded" if self._digit_model else "missing_or_failed"
                self._digit_attempted = True
        return self._digit_model

    def preload(self) -> None:
        try:
            self.get_ocr_reader()
        except OCRUnavailable:
            pass  # already logged; /health reports it and OCR returns 503
        self.get_digit_model()


registry = ModelRegistry()


# =====================================================================
# Service
# =====================================================================

class AIService:

    def __init__(self, models: ModelRegistry = registry):
        self.models = models

    def process_image(self, image_bytes: bytes) -> dict:
        started = time.perf_counter()

        try:
            original = load_image(image_bytes)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"Invalid image: {type(exc).__name__}") from exc

        reader = self.models.get_ocr_reader()       # required -> may raise OCRUnavailable
        digit_model = self.models.get_digit_model()  # optional -> may be None

        # ---- whole-image OCR on an (optionally) downscaled copy ----
        work, scale = downscale(original, settings.OCR_MAX_IMAGE_SIDE)
        detections = run_ocr(reader, work)
        # Map boxes back to full resolution so every crop below is taken
        # from the original pixels.
        detections = scale_detections(detections, 1.0 / scale)

        coarse, _alternates = guess_reading(detections, original.height)

        # ---- second OCR pass on the full-resolution crop ----
        rescan = rescan_candidate(reader, original, coarse) if coarse is not None else None
        agrees = readings_agree(coarse, rescan)

        bbox = (coarse["x0"], coarse["y0"], coarse["x1"], coarse["y1"]) if coarse else None

        # ---- trained digit model ----
        model_result = None
        if digit_model is not None and bbox is not None:
            try:
                model_result = digit_model.predict_region(original, bbox)
            except Exception as exc:  # noqa: BLE001 - never report a prediction that failed
                logger.error("ml.digit_model_inference_failed", exc_info=exc)
                model_result = None

        fused = fuse_readings(
            coarse,
            rescan,
            agrees,
            model_result,
            min_reading_confidence=MIN_READING_CONFIDENCE,
            model_min_confidence=settings.DIGIT_MODEL_MIN_CONFIDENCE,
            model_override_confidence=settings.DIGIT_MODEL_OVERRIDE_CONFIDENCE,
        )

        # ---- quality signals on the full-resolution reading crop ----
        meter_type, lcd_fraction = detect_meter_type(original, bbox)
        crop = padded_crop(original, bbox)[0] if bbox else original
        blur_score = compute_blur_score(crop)
        glare_ratio = compute_glare_ratio(crop)

        band_start = original.height * (1 - WATERMARK_BAND_FRACTION)
        relevant_detection_count = sum(1 for d in detections if d["y0"] < band_start)

        classification = classify_image(
            meter_type,
            blur_score,
            glare_ratio,
            relevant_detection_count,
            coarse,
            agrees,
            blur_threshold=settings.BLUR_THRESHOLD,
        )

        watermark = parse_watermark(detections, original.height)
        serial = find_serial_number(detections, original.height, coarse["boxes"] if coarse else [])
        serial_readable = serial is not None and serial["confidence"] >= MIN_SERIAL_CONFIDENCE

        return {
            # final reading
            "reading": fused.reading,
            "reading_value": fused.value,
            "reading_confidence": round(fused.confidence, 4) if fused.confidence is not None else None,
            "reading_source": fused.source,
            "fusion_decision": fused.decision,
            "fusion_notes": fused.notes,
            "model_comparable": fused.model_comparable,
            # model
            "model_available": digit_model is not None,
            "model_result": (
                {
                    "text": model_result.get("raw_text"),
                    "confidence": round(float(model_result["confidence"]), 4),
                    "mean_confidence": round(float(model_result["mean_confidence"]), 4),
                }
                if model_result
                else None
            ),
            "model_version": MODEL_VERSION if digit_model is not None else "easyocr-only",
            # OCR passes
            "coarse_reading": coarse["text"] if coarse else None,
            "coarse_confidence": round(float(coarse["confidence"]), 4) if coarse else None,
            "rescan_reading": rescan["text"] if rescan else None,
            "rescan_confidence": round(float(rescan["confidence"]), 4) if rescan else None,
            "ocr_agrees": agrees,
            # classification
            "classification_id": classification["id"],
            "classification": classification["label"],
            "classification_category": classification["category"],
            "classification_reasons": classification["reasons"],
            # meter / quality
            "meter_type": meter_type,
            "lcd_area_fraction": round(lcd_fraction, 4),
            "crop_blur_score": round(blur_score, 2),
            "glare_ratio": round(glare_ratio, 4),
            "image_width": original.width,
            "image_height": original.height,
            "ocr_scale": round(scale, 4),
            # serial / watermark
            "serial_number": serial["value"] if serial_readable else None,
            "serial_confidence": round(float(serial["confidence"]), 4) if serial_readable else None,
            "serial_source": serial.get("source") if serial_readable else None,
            "timestamp": watermark["timestamp"],
            "latitude": watermark["latitude"],
            "longitude": watermark["longitude"],
            "consumer_or_meter_id": watermark["consumer_or_meter_id"],
            "pipeline_ms": int((time.perf_counter() - started) * 1000),
        }
