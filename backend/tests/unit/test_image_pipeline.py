"""
Image helpers: EXIF orientation, downscaling, meter-type heuristic,
classification taxonomy, digit model loading. No EasyOCR needed.
"""

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.ml.meter_core import (
    CLASSIFICATIONS,
    METER_DIGITAL,
    METER_ELECTROMECHANICAL,
    METER_UNKNOWN,
    classify_image,
    detect_meter_type,
    downscale,
    load_image,
    scale_detections,
)


def _jpeg_with_orientation(width, height, orientation) -> bytes:
    image = Image.new("RGB", (width, height), "white")
    # mark the top-left corner red so rotation is observable
    for x in range(10):
        for y in range(10):
            image.putpixel((x, y), (255, 0, 0))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif.tobytes(), quality=95)
    return buffer.getvalue()


def test_load_image_applies_exif_rotation():
    # Orientation 6 = rotate 90 CW for display: 400x200 stored -> 200x400 shown
    image = load_image(_jpeg_with_orientation(400, 200, 6))
    assert image.size == (200, 400)
    # the red marker moved from top-left to top-right
    r, g, b = image.getpixel((195, 4))
    assert r > 200 and g < 80


def test_load_image_without_exif_is_unchanged():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 100), "white").save(buffer, format="PNG")
    assert load_image(buffer.getvalue()).size == (300, 100)


def test_downscale_keeps_aspect_ratio_and_maps_boxes_back():
    image = Image.new("RGB", (4000, 3000))
    small, scale = downscale(image, 1600)
    assert small.size == (1600, 1200) and scale == pytest.approx(0.4)
    box = [{"x0": 100, "y0": 50, "x1": 200, "y1": 90, "height": 40, "text": "1"}]
    mapped = scale_detections(box, 1 / scale)[0]
    assert mapped["x0"] == pytest.approx(250) and mapped["height"] == pytest.approx(100)


def test_downscale_disabled_or_small_image_untouched():
    image = Image.new("RGB", (800, 600))
    assert downscale(image, 0)[1] == 1.0
    assert downscale(image, 1600)[0] is image


def test_meter_type_uses_reading_crop_not_whole_photo():
    # Green wall everywhere, but the reading region is grey -> not digital.
    image = Image.new("RGB", (1000, 1000), (40, 200, 60))
    for x in range(380, 640):
        for y in range(440, 560):
            image.putpixel((x, y), (128, 128, 128))
    kind, _ = detect_meter_type(image, (450, 480, 570, 520))
    assert kind in (METER_ELECTROMECHANICAL, METER_UNKNOWN)
    assert kind != METER_DIGITAL


def test_meter_type_digital_lcd_crop():
    image = Image.new("RGB", (1000, 1000), (200, 200, 200))
    arr = np.array(image)
    arr[400:600, 300:700] = (60, 190, 120)  # green LCD panel around digits
    kind, fraction = detect_meter_type(Image.fromarray(arr), (420, 470, 580, 530))
    assert kind == METER_DIGITAL and fraction > 0.12


def test_meter_type_unknown_without_reading_region():
    assert detect_meter_type(Image.new("RGB", (100, 100)), None)[0] == METER_UNKNOWN


def test_spelling_is_electromechanical_everywhere():
    assert all(meter in (METER_DIGITAL, METER_ELECTROMECHANICAL) for _, meter in CLASSIFICATIONS)
    from app.models.enums import MeterType

    assert METER_ELECTROMECHANICAL == MeterType.ELECTROMECHANICAL.value


def test_classify_unknown_meter_has_no_label_but_keeps_category():
    out = classify_image(METER_UNKNOWN, 500, 0.0, 10, {"text": "1"}, True)
    assert out["category"] == "ok" and out["label"] is None


def test_classify_labels_match_ai_classification_enum():
    from app.models.enums import AIClassification

    labels = {label for _, label in CLASSIFICATIONS.values()}
    assert labels == {member.value for member in AIClassification}


def test_blur_threshold_is_configurable():
    blurry = classify_image(METER_DIGITAL, 50, 0.0, 10, {"text": "1"}, True, blur_threshold=60)
    sharp = classify_image(METER_DIGITAL, 50, 0.0, 10, {"text": "1"}, True, blur_threshold=40)
    assert blurry["category"] == "blur" and sharp["category"] == "ok"


# ---------------------------------------------------------------------
# Digit model loading (skipped when torch is not installed)
# ---------------------------------------------------------------------

def test_digit_model_checkpoint_loads_and_has_six_heads():
    torch = pytest.importorskip("torch")
    from app.ml.digit_model import CHECKPOINT_PATH, MAX_DIGITS, load_digit_model

    model = load_digit_model()
    assert model is not None, f"checkpoint at {CHECKPOINT_PATH} failed to load"
    out = model.net(torch.zeros(1, 3, 64, 192))
    assert tuple(out.shape) == (1, MAX_DIGITS, 10)


def test_missing_or_corrupt_checkpoint_returns_none(tmp_path: Path):
    pytest.importorskip("torch")
    from app.ml.digit_model import load_digit_model

    assert load_digit_model(tmp_path / "missing.pt") is None
    corrupt = tmp_path / "corrupt.pt"
    corrupt.write_bytes(b"not a checkpoint")
    assert load_digit_model(corrupt) is None
