"""
Meter-reading pipeline (detector det_r2 + reader reader_r2): real photos + fakes for failure paths.

Fixtures are real PSPCL photos with the GPS/time band masked (tests/fixtures/meter_images/README.md).
Assertions print image names only, never account data.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from app.ml.meter_reader import policy
from app.ml.meter_reader.pipeline import (
    MeterReadingPipeline,
    ModelUnavailable,
    load_config,
    load_pipeline,
    normalise_reading,
)

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "meter_images"
MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "meter_reader"
needs_models = pytest.mark.skipif(not (MODEL_DIR / "model_registry.json").exists(), reason="meter_reader model files not present")


def photo(name: str) -> bytes:
    return (FIX / name).read_bytes()


def jpeg(img_bgr, q=92) -> bytes:
    return cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


@pytest.fixture(scope="module")
def pipe():
    return load_pipeline()


class FakeDetector:
    def __init__(self, dets):
        self.dets = dets

    def detect(self, img, conf=0.1, iou=0.7, max_det=10):
        return [d for d in self.dets if d[1] >= conf]


class FakeReader:
    def __init__(self, text="12345", conf=0.99, exc=None):
        self.text, self.conf, self.exc = text, conf, exc

    def read(self, crops):
        if self.exc:
            raise self.exc
        return [(self.text, self.conf, [self.conf] * len(self.text)) for _ in crops]


def fake_pipe(detector, reader):
    return MeterReadingPipeline(load_config(MODEL_DIR), detector=detector, reader=reader)


# ---------------------------------------------------------------- real photos
@needs_models
def test_clear_lcd_reads_and_is_only_suggested(pipe):
    r = pipe.predict_meter(photo("lcd_clear.jpg"))
    assert r["success"] is True
    assert r["reading"] == json.loads((FIX / "expected.json").read_text())["lcd_clear.jpg"]["expected_reading"]
    assert r["decision"] == policy.AUTO_SUGGEST
    assert r["requires_confirmation"] is True            # never auto-submitted
    assert r["display_type"] == "lit_lcd" and r["meter_type"] == "lcd"
    x1, y1, x2, y2 = r["bbox"]
    assert 0 <= x1 < x2 <= r["image"]["width"] and 0 <= y1 < y2 <= r["image"]["height"]
    assert r["confidence"]["calibrated"] is False
    assert 0 < r["confidence"]["detector"] <= 1 and 0 < r["confidence"]["reader"] <= 1


@needs_models
def test_faint_lcd_is_not_auto_suggested(pipe):
    r = pipe.predict_meter(photo("lcd_faint.jpg"))
    assert r["decision"] != policy.AUTO_SUGGEST
    if r["decision"] == policy.NEEDS_CONFIRMATION:
        assert r["reading"] == "13246"


@needs_models
def test_blurry_photo_is_never_auto_suggested(pipe):
    real = pipe.predict_meter(photo("lcd_blurry.jpg"))
    assert real["decision"] != policy.AUTO_SUGGEST
    img = cv2.imdecode(np.frombuffer(photo("lcd_clear.jpg"), np.uint8), cv2.IMREAD_COLOR)
    heavy = pipe.predict_meter(jpeg(cv2.GaussianBlur(img, (0, 0), 9)))
    assert heavy["decision"] != policy.AUTO_SUGGEST
    if heavy["decision"] == policy.MANUAL:
        assert heavy["reading"] is None


@needs_models
def test_drum_meter_requires_manual_reading(pipe):
    r = pipe.predict_meter(photo("drum.jpg"))
    assert r["display_detected"] is True
    assert r["decision"] == policy.MANUAL
    assert "drum_counter_not_supported" in r["reasons"]
    assert r["reading"] is None and r["success"] is False


@needs_models
def test_no_display_requires_manual_reading(pipe):
    # an unreadable (smeared) display: det_r2 found nothing; det_mv1 finds the window but
    # nothing may be read from it, and the photo check advises a retake
    r = pipe.predict_meter(photo("no_display.jpg"))
    assert r["reading"] is None and r["decision"] == policy.MANUAL
    if r["display_detected"] is False:
        assert "no_display_detected" in r["reasons"]
    if pipe.classifier is not None:
        assert r["photo_check"]["retake"] is True
    blank = pipe.predict_meter(jpeg(np.full((1280, 720, 3), 200, np.uint8)))
    assert blank["display_detected"] is False and blank["reading"] is None


@needs_models
def test_large_image_is_downscaled_and_bbox_mapped_back(pipe):
    img = cv2.imdecode(np.frombuffer(photo("lcd_clear.jpg"), np.uint8), cv2.IMREAD_COLOR)
    big = cv2.resize(img, (img.shape[1] * 4, img.shape[0] * 4), interpolation=cv2.INTER_CUBIC)   # 2880x5120
    r = pipe.predict_meter(jpeg(big, 85))
    small = pipe.predict_meter(photo("lcd_clear.jpg"))
    assert r["image"] == {"width": 2880, "height": 5120}
    assert r["reading"] == small["reading"]
    assert np.allclose(np.array(r["bbox"]) / 4, small["bbox"], atol=12)


@needs_models
def test_multiple_detected_displays_are_flagged(pipe):
    """Two different meters in one frame: the pipeline must not silently pick one."""
    a = cv2.imdecode(np.frombuffer(photo("lcd_clear.jpg"), np.uint8), cv2.IMREAD_COLOR)
    b = cv2.imdecode(np.frombuffer(photo("lcd_faint.jpg"), np.uint8), cv2.IMREAD_COLOR)
    both = np.hstack([a, cv2.resize(b, (a.shape[1], a.shape[0]))])
    r = pipe.predict_meter(jpeg(both))
    assert r["detections"] >= 2
    assert "multiple_displays_detected" in r["warnings"]
    assert r["decision"] != policy.AUTO_SUGGEST


# ---------------------------------------------------------------- invalid input
@needs_models
@pytest.mark.parametrize("data,reason", [(b"", "empty_image"), (b"\x00garbage" * 100, "not_an_image"),
                                         (b"GIF89a" + b"\x00" * 50, "not_an_image")])
def test_invalid_or_empty_image(pipe, data, reason):
    r = pipe.predict_meter(data)
    assert r["success"] is False and r["reading"] is None
    assert r["decision"] == policy.MANUAL and r["reasons"] == [reason]


@needs_models
def test_tiny_image_rejected(pipe):
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), "white").save(buf, "PNG")
    r = pipe.predict_meter(buf.getvalue())
    assert r["reasons"] == ["image_too_small"] and r["reading"] is None


# ---------------------------------------------------------------- confidence / failures (fakes)
def _clear_img():
    return photo("lcd_clear.jpg")


@needs_models
def test_low_detector_confidence_needs_confirmation(pipe):
    real = pipe.predict_meter(_clear_img())
    p = fake_pipe(FakeDetector([(real["bbox"], 0.30)]), pipe.reader)
    r = p.predict_meter(_clear_img())
    assert r["decision"] == policy.NEEDS_CONFIRMATION
    assert "low_detector_confidence" in r["reasons"] and r["reading"] == real["reading"]


@needs_models
def test_low_reader_confidence_needs_confirmation(pipe):
    real = pipe.predict_meter(_clear_img())
    p = fake_pipe(FakeDetector([(real["bbox"], 0.8)]), FakeReader("20252", conf=0.4))
    r = p.predict_meter(_clear_img())
    assert r["decision"] == policy.NEEDS_CONFIRMATION and "low_reader_confidence" in r["reasons"]


@needs_models
def test_reader_failure_never_fabricates(pipe):
    real = pipe.predict_meter(_clear_img())
    p = fake_pipe(FakeDetector([(real["bbox"], 0.8)]), FakeReader(exc=RuntimeError("boom")))
    r = p.predict_meter(_clear_img())
    assert r["success"] is False and r["reading"] is None
    assert r["decision"] == policy.MANUAL and r["reasons"] == ["reader_failed"]
    assert any(w.startswith("reader_error") for w in r["warnings"])


@needs_models
def test_detector_failure_never_fabricates(pipe):
    class Boom:
        def detect(self, *a, **k):
            raise RuntimeError("onnx")
    r = fake_pipe(Boom(), pipe.reader).predict_meter(_clear_img())
    assert r["reading"] is None and r["decision"] == policy.MANUAL and r["reasons"] == ["inference_failed"]


@needs_models
def test_empty_reader_output_is_unreadable(pipe):
    real = pipe.predict_meter(_clear_img())
    r = fake_pipe(FakeDetector([(real["bbox"], 0.8)]), FakeReader("", conf=0.0)).predict_meter(_clear_img())
    assert r["reading"] is None and "unreadable_display" in r["reasons"]


def test_model_unavailable(tmp_path):
    with pytest.raises(ModelUnavailable):
        load_config(tmp_path)                       # no registry
    (tmp_path / "model_registry.json").write_text((MODEL_DIR / "model_registry.json").read_text())
    with pytest.raises(ModelUnavailable):
        MeterReadingPipeline(load_config(tmp_path))  # registry but no model files


# ---------------------------------------------------------------- helpers / policy
@pytest.mark.parametrize("raw,expected", [("0020252", "20252"), ("20252", "20252"), ("000", "0"), ("", "")])
def test_leading_zeros(raw, expected):
    assert normalise_reading(raw) == expected


def test_policy_variable_length_and_drum():
    th = json.loads((MODEL_DIR / "model_registry.json").read_text())["thresholds"]
    base = {"display_detected": True, "display_type": "lit_lcd", "detector_confidence": 0.8, "reader_confidence": 0.99,
            "variant_agreement": 1.0, "complete": True, "crop_sharpness": 100, "image_sharpness": 200,
            "image_glare_fraction": 0.0, "conflicting_display": False}
    assert policy.decide({**base, "reading": "20252"}, th)[0] == policy.AUTO_SUGGEST
    assert policy.decide({**base, "reading": "1234567"}, th) == (policy.NEEDS_CONFIRMATION, ["unusual_reading_length"])
    assert policy.decide({**base, "reading": "12"}, th)[0] == policy.MANUAL
    assert policy.decide({**base, "reading": "20252", "display_type": "drum"}, th)[0] == policy.MANUAL
    assert policy.decide({**base, "reading": "20252", "complete": False}, th) == (policy.NEEDS_CONFIRMATION, ["possible_partial_reading"])
