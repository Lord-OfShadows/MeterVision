"""
app/services/meter_reader_ocr.py

Runs the post-submit photo check (POST /ocr/process/{image_id}) with the
new meter-reading model (detector det_r2 + digit reader reader_r2, the same
pipeline as POST /api/v1/ml/read-meter) instead of EasyOCR.

The adapter returns the same result dictionary as AIService.process_image,
so OCRService, its validation rules, the database columns and the app are
unchanged. Mapping, chosen to stay conservative:

  model decision        category     effect in OCRService
  auto_suggest          ok           status success -> compared with the
                                     officer's value (match / mismatch)
  needs_confirmation    mismatch     low_confidence -> "inconclusive",
                                     candidate kept for the reviewer
  manual, severe blur   blur         low_confidence + image-quality note
  manual, drum counter  mismatch     "unsupported" (model can't read drums)
  manual, other         mismatch     low_confidence -> "inconclusive"
  glare (LCD, not auto) reflection   low_confidence + image-quality note

Only auto_suggest results can mark a reading as a mismatch, because only
they passed every agreement / completeness check. The officer's
reading_value is never changed here.

With the madhav_model files (det_mv1 + rdr_mv2 + classifier):
  * verify: the officer's value is checked against the photo directly
    (CTC score of that exact number). verify accepted -> the photo supports
    the officer's reading (OCRService turns an inconclusive check into a
    match). A failed verify alone never marks a reading wrong.
  * classifier says "no meter" and no display was found -> irrelevant.
  * the classifier's meter type is used when the display-type rule is unsure.

If the model files are missing or failed to load, the old EasyOCR pipeline
(AIService) is used instead, so the check keeps working.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Callable

from app.core.logging import get_logger
from app.ml.meter_core import CLASSIFICATIONS
from app.ml.meter_reader import policy
from app.services.ai_service import OCRUnavailable
from app.services.meter_reader_service import MeterReaderModels, meter_reader_models

logger = get_logger(__name__)

READING_SOURCE = "meter_reader"

_REASON_TEXT = {
    "no_display_detected": "No meter display was found in the photo.",
    "drum_counter_not_supported": "Mechanical drum counter: the model does not read these yet.",
    "severe_blur": "The display is too blurred to read.",
    "unreadable_display": "The digits on the display could not be read.",
    "display_type_unlit_lcd": "Unlit / faint LCD: the reading needs a manual check.",
    "display_type_unknown": "Display type unclear: the reading needs a manual check.",
    "low_detector_confidence": "The display was found with low confidence.",
    "low_reader_confidence": "The digits were read with low confidence.",
    "crop_variants_disagree": "Slightly different crops of the display gave different readings.",
    "possible_partial_reading": "A wider crop gave a different reading (a digit may be cut off).",
    "blurry_display": "The display is somewhat blurred.",
    "glare": "Glare on the display glass.",
    "multiple_displays_disagree": "Two displays in the photo show different numbers.",
    "unusual_reading_length": "Unusual number of digits.",
    "image_too_small": "The photo is too small.",
    "inference_failed": "The model failed on this photo.",
}

_METER_TYPE = {"lcd": "digital", "drum": "electromechanical"}


def _category(result: dict, meter_type: str) -> str:
    pc = result.get("photo_check") or {}
    if pc.get("meter_type") == "no_meter" and not result.get("display_detected"):
        return "irrelevant"
    if result["decision"] == policy.AUTO_SUGGEST:
        return "ok"
    reasons = result.get("reasons") or []
    label = (result.get("quality") or {}).get("label")
    if "severe_blur" in reasons or label == "severe_blur":
        return "blur"
    if label == "glare" and meter_type == "digital":
        return "reflection"
    return "mismatch"   # "the digits could not be confirmed" - not a photo-quality verdict


def to_ocr_result(result: dict) -> dict:
    """Convert a predict_meter() result into AIService.process_image() format."""
    meter_type = _METER_TYPE.get(result.get("meter_type"), "unknown")
    pc = result.get("photo_check") or {}
    cls = pc.get("classifier") or {}
    if meter_type == "unknown" and pc.get("meter_type") in ("digital", "electromechanical"):
        meter_type = pc["meter_type"]
    elif meter_type == "unknown" and pc.get("meter_type") == "no_meter" and cls.get("meter_type_probs"):
        probs = cls["meter_type_probs"]   # the PSPCL classes need a meter type even for irrelevant photos
        meter_type = max(("digital", "electromechanical"), key=lambda k: probs.get(k, 0.0))
    category = _category(result, meter_type)
    class_id, class_label = CLASSIFICATIONS.get((category, meter_type), (None, None))

    reading = result.get("reading")
    try:
        value = Decimal(reading) if reading else None
    except InvalidOperation:
        reading, value = None, None

    conf = result.get("confidence") or {}
    quality = result.get("quality") or {}
    image = result.get("image") or {}
    reasons = result.get("reasons") or []
    texts = [_REASON_TEXT.get(code, code) for code in reasons]
    if result["decision"] == policy.AUTO_SUGGEST:
        texts = ["Reading found with full agreement across crops; no blur or glare detected."]

    return {
        "reading": reading,
        "reading_value": value,
        "reading_confidence": conf.get("reader"),
        "reading_source": READING_SOURCE,
        "model_comparable": result.get("display_type") != "drum",
        "model_version": result.get("model_version"),
        "classification_id": class_id,
        "classification": class_label,
        "classification_category": category,
        "classification_reasons": texts,
        "meter_type": meter_type,
        # the old blur/glare columns use a different scale; leave them empty
        "crop_blur_score": None,
        "glare_ratio": None,
        "image_width": image.get("width"),
        "image_height": image.get("height"),
        # the new model does not read the serial number
        "serial_number": None,
        "serial_confidence": None,
        # extra detail kept in ocr_results.raw_output
        "engine": READING_SOURCE,
        "decision": result["decision"],
        "decision_reasons": reasons,
        "display_type": result.get("display_type"),
        "detector_confidence": conf.get("detector"),
        "variant_agreement": conf.get("variant_agreement"),
        "complete_on_wider_crop": conf.get("complete_on_wider_crop"),
        "quality_label": quality.get("label"),
        "bbox": result.get("bbox"),
        "pipeline_ms": result.get("processing_ms"),
        "verify": result.get("verify"),
        "verify_accepted": bool((result.get("verify") or {}).get("accepted")),
        "photo_check": {k: v for k, v in pc.items() if k != "classifier"} or None,
        "classifier": cls or None,
    }


class MeterReaderOCR:
    """Drop-in replacement for AIService inside OCRService."""

    def __init__(self, fallback_factory: Callable[[], object], models: MeterReaderModels = meter_reader_models):
        self.models = models
        self.fallback_factory = fallback_factory

    supports_verify = True

    def process_image(self, image_bytes: bytes, officer_value=None) -> dict:
        """officer_value: the reading the officer entered; used only to verify the
        photo against it, never changed."""
        pipeline = self.models.load()
        if pipeline is None:
            logger.warning("ocr.meter_reader_unavailable_using_legacy",
                           extra={"state": self.models.status.state})
            return self.fallback_factory().process_image(image_bytes)

        typed = None
        if officer_value is not None:
            try:
                typed = str(int(Decimal(str(officer_value))))
            except (InvalidOperation, ValueError):
                typed = None
        try:
            result = pipeline.predict_meter(image_bytes, typed=typed)
        except TypeError:   # an older pipeline without verify
            result = pipeline.predict_meter(image_bytes)
        if result.get("image") is None:
            raise ValueError("Invalid image: it could not be decoded.")
        if "inference_failed" in (result.get("reasons") or []):
            raise OCRUnavailable("meter reader inference failed")
        return to_ocr_result(result)


# ----------------------------------------------------------------------
# 9-class label (the PSPCL taxonomy in app/ml/meter_core.CLASSIFICATIONS)
# ----------------------------------------------------------------------
# Rule-based, not a trained classifier. It is decided AFTER the reading is
# compared with the officer's value, because "Reading Mismatch" and
# "Image OK" depend on that comparison:
#
#   blur / reflection / irrelevant photo   -> that class (photo problem first)
#   validated match                         -> Image OK
#   validated mismatch (auto_suggest only)  -> Reading Mismatch
#   any model reading == officer's value    -> Image OK  (exact agreement; the
#                                              null controls found 0 chance
#                                              matches in ~11,000 trials)
#   otherwise                               -> no class (None): the photo could
#                                              not be judged, e.g. drums
#
# Meter type comes from the display-type rule (lit / unlit LCD -> digital,
# drum -> electromechanical). When it is unknown, no class is assigned.

def nine_class(result: dict, validation_status: str | None, officer_value) -> tuple[int | None, str | None, str]:
    """Returns (class id, class label, basis)."""
    meter = result.get("meter_type")
    if meter not in ("digital", "electromechanical"):
        return None, None, "meter_type_unknown"
    cat = result.get("classification_category")
    if cat in ("blur", "reflection", "irrelevant"):
        basis = "photo_quality"
    elif validation_status == "match":
        cat, basis = "ok", ("verified_by_photo" if result.get("verify_upgraded") else "validated_match")
    elif validation_status == "mismatch":
        cat, basis = "mismatch", "validated_mismatch"
    elif result.get("reading_value") is not None and officer_value is not None \
            and int(result["reading_value"]) == int(Decimal(str(officer_value))):
        cat, basis = "ok", "exact_agreement"
    else:
        return None, None, "undetermined"
    class_id, label = CLASSIFICATIONS.get((cat, meter), (None, None))
    return class_id, label, basis if label else "no_class_for_combination"
