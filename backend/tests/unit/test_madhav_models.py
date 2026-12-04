"""
madhav_model integration: ONNX reader, CTC verify, photo classifier / retake advice,
and how they feed the post-submit photo check. Real masked fixtures + fakes.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.ml.meter_reader import policy
from app.ml.meter_reader.classifier import RETAKE_MESSAGES, photo_check
from app.ml.meter_reader.pipeline import MeterReadingPipeline, load_config
from app.ml.meter_reader.reader import OnnxDigitReader, ctc_logprob, load_reader, verify_score
from app.services.meter_reader_ocr import nine_class, to_ocr_result

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "meter_images"
MODELS = Path(__file__).resolve().parents[2] / "models"
NEW = MODELS / "meter_reader"
OLD = MODELS / "meter_reader_r2"
REG = json.loads((NEW / "model_registry.json").read_text()) if (NEW / "model_registry.json").exists() else {}
has_new = pytest.mark.skipif(not REG.get("classifier") or not (NEW / REG["classifier"]["file"]).exists(),
                             reason="madhav_model files not present")
has_old = pytest.mark.skipif(not (OLD / "model_registry.json").exists(), reason="det_r2 / reader_r2 not present")

GATE = {"readable_prob_min": 0.2, "min_sharpness": 25, "max_glare": 0.03, "min_brightness": 40.0, "need_display": True}


def photo(name: str) -> bytes:
    return (FIX / name).read_bytes()


def onehot_logits(text: str, T: int = 48, strong: float = 12.0) -> np.ndarray:
    """CTC logits that clearly spell `text` (blank between characters)."""
    seq = []
    for c in text:
        seq += [int(c) + 1, 0]
    seq += [0] * (T - len(seq))
    out = np.zeros((T, 11), np.float32)
    out[np.arange(T), seq[:T]] = strong
    return out


@pytest.fixture(scope="module")
def new_pipe():
    return MeterReadingPipeline(load_config(NEW))


# ---------------------------------------------------------------- CTC verify
def test_ctc_logprob_prefers_the_spelled_text():
    L = onehot_logits("20252")
    assert ctc_logprob(L, "20252") > ctc_logprob(L, "20952") + 10
    assert ctc_logprob(L, "20252") > ctc_logprob(L, "2025") + 10


def test_verify_score_accepts_exact_and_leading_zero_and_rejects_others():
    L = np.stack([onehot_logits("020252")] * 7)        # display shows a leading zero
    assert verify_score(L, "20252") > 0.9
    assert verify_score(L, "20952") < 0.01
    assert verify_score(L, "") == 0.0 and verify_score(L, "12a") == 0.0 and verify_score(None, "1") == 0.0


# ---------------------------------------------------------------- reader loading
@has_new
def test_reader_type_follows_file_suffix():
    assert isinstance(load_reader(NEW / REG["reader"]["file"]), OnnxDigitReader)


@has_old
def test_old_torch_reader_still_loads_as_fallback():
    pipe = MeterReadingPipeline(load_config(OLD))
    assert pipe.classifier is None
    r = pipe.predict_meter(photo("lcd_clear.jpg"))
    assert r["reading"] == "20252" and r["photo_check"] is None


# ---------------------------------------------------------------- real photos, new models
@has_new
def test_clear_lcd_reads_and_verifies(new_pipe):
    r = new_pipe.predict_meter(photo("lcd_clear.jpg"), typed="20252")
    assert r["reading"] == "20252" and r["decision"] == policy.AUTO_SUGGEST
    assert r["verify"]["accepted"] is True and r["requires_confirmation"] is True
    assert r["photo_check"]["retake"] is False and r["photo_check"]["meter_type"] == "digital"
    wrong = new_pipe.predict_meter(photo("lcd_clear.jpg"), typed="20952")
    assert wrong["verify"]["accepted"] is False


@has_new
def test_verify_handles_decimal_and_leading_zero_typed_values(new_pipe):
    assert new_pipe.predict_meter(photo("lcd_clear.jpg"), typed="020252.0")["verify"]["typed"] == "20252"


@has_new
def test_no_typed_value_means_no_verify(new_pipe):
    assert new_pipe.predict_meter(photo("lcd_clear.jpg"))["verify"] is None


@has_new
def test_drum_stays_manual(new_pipe):
    r = new_pipe.predict_meter(photo("drum.jpg"))
    assert r["decision"] == policy.MANUAL and r["reading"] is None


@has_new
def test_blank_photo_gets_retake_advice_and_no_reading(new_pipe):
    import cv2
    blank = cv2.imencode(".jpg", np.full((1280, 720, 3), 200, np.uint8))[1].tobytes()
    r = new_pipe.predict_meter(blank, typed="12345")
    assert r["reading"] is None and r["photo_check"]["retake"] is True
    assert r["verify"] == {"typed": "12345", "score": 0.0, "accepted": False}


@has_new
def test_invalid_image_has_no_photo_check(new_pipe):
    r = new_pipe.predict_meter(b"not an image")
    assert r["photo_check"] is None and r["reading"] is None


def test_classifier_failure_only_disables_retake_advice(tmp_path):
    reg = json.loads((NEW / "model_registry.json").read_text()) if REG else None
    if reg is None or not (NEW / reg["detector"]["file"]).exists():
        pytest.skip("models not present")
    for k in ("detector", "reader"):
        (tmp_path / reg[k]["file"]).write_bytes((NEW / reg[k]["file"]).read_bytes())
    (tmp_path / reg["classifier"]["file"]).write_bytes(b"broken")
    (tmp_path / "model_registry.json").write_text(json.dumps(reg))
    pipe = MeterReadingPipeline(load_config(tmp_path))
    assert pipe.classifier is None
    assert pipe.predict_meter(photo("lcd_clear.jpg"))["reading"] == "20252"


# ---------------------------------------------------------------- retake rules
@pytest.mark.parametrize("cls,found,reason", [
    ({"meter_type": "no_meter", "brightness": 120, "glare": 0, "sharpness": 500, "readable_prob": 0.9}, False, "no_meter"),
    ({"meter_type": "digital", "brightness": 20, "glare": 0, "sharpness": 500, "readable_prob": 0.9}, True, "too_dark"),
    ({"meter_type": "digital", "brightness": 120, "glare": 0.2, "sharpness": 500, "readable_prob": 0.9}, True, "glare"),
    ({"meter_type": "digital", "brightness": 120, "glare": 0, "sharpness": 5, "readable_prob": 0.9}, True, "blur"),
    ({"meter_type": "digital", "brightness": 120, "glare": 0, "sharpness": 500, "readable_prob": 0.9}, False, "display_not_found"),
    ({"meter_type": "digital", "brightness": 120, "glare": 0, "sharpness": 500, "readable_prob": 0.05}, True, "unreadable"),
])
def test_photo_check_reasons(cls, found, reason):
    pc = photo_check(cls, found, GATE)
    assert pc["retake"] is True and pc["reasons"][0] == reason and pc["message"] == RETAKE_MESSAGES[reason]


def test_photo_check_clear_photo():
    cls = {"meter_type": "digital", "brightness": 120, "glare": 0, "sharpness": 500, "readable_prob": 0.9}
    assert photo_check(cls, True, GATE) == {"retake": False, "reasons": [], "message": None,
                                            "meter_type": "digital", "readable": True}
    assert photo_check(None, True, GATE)["retake"] is False


# ---------------------------------------------------------------- 9 classes
def _result(**kw):
    base = {"decision": policy.MANUAL, "reasons": ["no_display_detected"], "display_detected": False,
            "display_type": "unknown", "meter_type": "unknown", "reading": None, "quality": {"label": "clear"},
            "confidence": {}, "image": {"width": 720, "height": 1280}, "model_version": "t", "processing_ms": 1}
    base.update(kw)
    return base


def test_no_meter_photo_is_irrelevant_with_most_likely_meter_type():
    pc = {"retake": True, "reasons": ["no_meter"], "message": "x", "meter_type": "no_meter", "readable": False,
          "classifier": {"meter_type_probs": {"digital": 0.1, "electromechanical": 0.3, "no_meter": 0.6}}}
    r = to_ocr_result(_result(photo_check=pc))
    assert r["classification_category"] == "irrelevant"
    assert r["classification"] == "Irrelevant Image — Electro Mechanical Meter"
    assert r["photo_check"] == {k: v for k, v in pc.items() if k != "classifier"}
    assert nine_class(r, "inconclusive", 100)[1] == "Irrelevant Image — Electro Mechanical Meter"


def test_classifier_meter_type_fills_in_unknown_display_type():
    pc = {"retake": False, "reasons": [], "message": None, "meter_type": "digital", "readable": True, "classifier": {}}
    r = to_ocr_result(_result(display_detected=True, reasons=["display_type_unknown"], photo_check=pc,
                              verify={"typed": "123", "score": 1.0, "accepted": True}))
    assert r["meter_type"] == "digital" and r["verify_accepted"] is True
    r["verify_upgraded"] = True
    assert nine_class(r, "match", 123) == (9, "Image OK — Digital Meter", "verified_by_photo")


def test_display_found_is_never_irrelevant_even_if_classifier_says_no_meter():
    pc = {"retake": True, "reasons": ["no_meter"], "message": "x", "meter_type": "no_meter", "readable": False,
          "classifier": {"meter_type_probs": {"digital": 0.5, "electromechanical": 0.1, "no_meter": 0.4}}}
    r = to_ocr_result(_result(display_detected=True, display_type="lit_lcd", meter_type="lcd", photo_check=pc))
    assert r["classification_category"] != "irrelevant"
