"""Mapping from the meter-reader result to the OCRService result format."""

from decimal import Decimal

import pytest

from app.services.ai_service import OCRUnavailable
from app.services.meter_reader_ocr import MeterReaderOCR, to_ocr_result
from app.services.ocr_service import decide_ocr_status
from app.models.enums import OCRStatus


def res(decision, reading=None, reasons=(), display_type="lit_lcd", meter_type="lcd", label="clear", reader=0.95):
    return {
        "decision": decision, "reading": reading, "reasons": list(reasons),
        "display_type": display_type, "meter_type": meter_type,
        "quality": {"label": label}, "image": {"width": 720, "height": 1280},
        "confidence": {"detector": 0.9, "reader": reader, "variant_agreement": 1.0, "complete_on_wider_crop": True},
        "model_version": "m", "bbox": [1, 2, 3, 4], "processing_ms": 90,
    }


def test_auto_suggest_is_usable():
    out = to_ocr_result(res("auto_suggest", "20252"))
    assert out["classification_category"] == "ok"
    assert out["reading_value"] == Decimal("20252")
    assert out["classification"] == "Image OK — Digital Meter"
    assert decide_ocr_status(out["reading"], out["reading_confidence"], out["classification_category"]) == OCRStatus.SUCCESS


def test_needs_confirmation_is_never_usable_even_when_confident():
    out = to_ocr_result(res("needs_confirmation", "13246", ["display_type_unlit_lcd"], display_type="unlit_lcd", reader=0.99))
    assert out["classification_category"] == "mismatch"
    assert out["reading"] == "13246"
    assert decide_ocr_status(out["reading"], out["reading_confidence"], out["classification_category"]) == OCRStatus.LOW_CONFIDENCE


@pytest.mark.parametrize("kwargs, category", [
    (dict(reasons=["severe_blur"], label="severe_blur"), "blur"),
    (dict(reasons=["drum_counter_not_supported"], display_type="drum", meter_type="drum"), "mismatch"),
    (dict(reasons=["no_display_detected"], display_type="unknown", meter_type="unknown"), "mismatch"),
])
def test_manual_categories(kwargs, category):
    out = to_ocr_result(res("manual", **kwargs))
    assert out["classification_category"] == category
    assert out["reading"] is None


def test_glare_on_lcd_is_reflection():
    out = to_ocr_result(res("needs_confirmation", "12345", ["glare"], label="glare"))
    assert out["classification_category"] == "reflection"
    assert out["classification"] == "Reflection — Digital Meter"


def test_drum_is_not_comparable():
    out = to_ocr_result(res("manual", reasons=["drum_counter_not_supported"], display_type="drum", meter_type="drum"))
    assert out["model_comparable"] is False
    assert out["meter_type"] == "electromechanical"


class FakeModels:
    def __init__(self, pipeline):
        self.pipeline = pipeline

        class S:
            state = "loaded"
        self.status = S()

    def load(self):
        return self.pipeline


class FakePipe:
    def __init__(self, out):
        self.out = out

    def predict_meter(self, data):
        return self.out


def test_invalid_image_raises_value_error():
    engine = MeterReaderOCR(lambda: None, FakeModels(FakePipe({**res("manual", reasons=["invalid_image"]), "image": None})))
    with pytest.raises(ValueError):
        engine.process_image(b"x")


def test_inference_failure_is_unavailable():
    engine = MeterReaderOCR(lambda: None, FakeModels(FakePipe(res("manual", reasons=["inference_failed"]))))
    with pytest.raises(OCRUnavailable):
        engine.process_image(b"x")


def test_falls_back_when_model_missing():
    class Legacy:
        def process_image(self, data):
            return {"reading": "1", "reading_source": "legacy"}
    engine = MeterReaderOCR(lambda: Legacy(), FakeModels(None))
    assert engine.process_image(b"x")["reading_source"] == "legacy"


# ---- 9-class label
from app.services.meter_reader_ocr import nine_class


def _r(cat="mismatch", meter="digital", value="20252"):
    return {"classification_category": cat, "meter_type": meter,
            "reading_value": Decimal(value) if value else None}


@pytest.mark.parametrize("result, status, officer, expected", [
    (_r("ok"), "match", 20252, (9, "validated_match")),
    (_r("ok"), "mismatch", 20952, (5, "validated_mismatch")),
    (_r("ok", "electromechanical"), "match", 20252, (1, "validated_match")),
    (_r("blur"), "inconclusive", 20252, (3, "photo_quality")),
    (_r("blur", "electromechanical", None), "unsupported", 1, (2, "photo_quality")),
    (_r("reflection"), "inconclusive", 1, (6, "photo_quality")),
    (_r(), "inconclusive", 20252.0, (9, "exact_agreement")),
    (_r(), "inconclusive", 99999, (None, "undetermined")),
    (_r(value=None), "inconclusive", 20252, (None, "undetermined")),
    (_r(meter="unknown"), "match", 20252, (None, "meter_type_unknown")),
    (_r("reflection", "electromechanical"), "inconclusive", 1, (None, "no_class_for_combination")),
])
def test_nine_class(result, status, officer, expected):
    class_id, label, basis = nine_class(result, status, officer)
    assert (class_id, basis) == expected
    assert (label is None) == (class_id is None)
