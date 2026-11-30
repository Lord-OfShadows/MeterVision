from decimal import Decimal

import pytest

from app.ml.fusion import fuse_readings
from app.ml.reading_parser import parse_reading
from app.services.validation_rules import (
    INCONCLUSIVE,
    MATCH,
    MISMATCH,
    UNSUPPORTED,
    check_meter_number,
    compare_with_officer,
    detect_consumption_anomalies,
    image_quality_finding,
)

# ---------------------------------------------------------------------
# reading_parser
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("12450", Decimal("12450")),
        ("012450", Decimal("12450")),
        (" 12 450 ", Decimal("12450")),
        ("12,450", Decimal("12450")),
        ("12450.5", Decimal("12450.5")),
        ("12450.55", Decimal("12450.55")),
        ("12450kWh", Decimal("12450")),
        ("12O45", Decimal("12045")),       # one O -> 0 in a digit context
        ("1245l", Decimal("12451")),       # one l -> 1
        ("12450.", Decimal("12450")),
    ],
)
def test_parse_valid(raw, expected):
    parsed = parse_reading(raw)
    assert parsed.is_valid, parsed.reason
    assert parsed.value == expected


@pytest.mark.parametrize(
    "raw",
    [
        "12OO5",        # two look-alikes: ambiguous
        "ABCDE",
        "12.4.5",
        "12450.555",    # 3 decimals
        "123456789",    # 9 integer digits > NUMERIC(10,2)
        ".5",
        "1O",           # look-alike but < 75% digits
        "12-45",
    ],
)
def test_parse_rejects_invalid(raw):
    assert not parse_reading(raw).is_valid


def test_parse_empty():
    assert parse_reading(None).status == "empty"
    assert parse_reading("   ").status == "empty"


# ---------------------------------------------------------------------
# fusion
# ---------------------------------------------------------------------

KW = dict(min_reading_confidence=0.40, model_min_confidence=0.55, model_override_confidence=0.90)


def ocr(text, conf):
    return {"text": text, "confidence": conf}


def model(raw, conf):
    return {"raw_text": raw, "text": raw.lstrip("0") or "0", "confidence": conf}


def test_fusion_agreement():
    r = fuse_readings(ocr("12450", 0.8), ocr("12450", 0.9), True, model("012450", 0.7), **KW)
    assert r.decision == "agreement" and r.value == Decimal("12450") and r.source == "model+ocr"


def test_fusion_disagreement_with_corroborated_ocr_goes_to_review():
    # Both OCR passes agree on 12450; the model says 12460 with 0.95.
    r = fuse_readings(ocr("12450", 0.8), ocr("12450", 0.9), True, model("012460", 0.95), **KW)
    assert r.decision == "disagreement" and r.reading is None


def test_fusion_model_overrides_uncorroborated_ocr_only_when_very_confident():
    weak_ocr = ocr("12450", 0.7)  # no rescan, coarse conf >= 0.55 -> usable but uncorroborated
    strong = fuse_readings(weak_ocr, None, False, model("012460", 0.95), **KW)
    assert strong.decision == "model_override" and strong.value == Decimal("12460")
    medium = fuse_readings(weak_ocr, None, False, model("012460", 0.70), **KW)
    assert medium.decision == "disagreement" and medium.reading is None


def test_fusion_low_model_confidence_ignored():
    r = fuse_readings(ocr("12450", 0.8), ocr("12450", 0.9), True, model("012460", 0.50), **KW)
    assert r.decision == "ocr_only" and r.value == Decimal("12450")


def test_fusion_decimal_reading_not_comparable_with_6_digit_model():
    r = fuse_readings(ocr("12450.5", 0.8), ocr("12450.5", 0.9), True, model("012450", 0.99), **KW)
    assert r.decision == "ocr_only" and r.value == Decimal("12450.5")
    assert r.model_comparable is False


def test_fusion_rejects_garbage_ocr_text():
    r = fuse_readings(ocr("12OO5", 0.9), ocr("12OO5", 0.9), True, None, **KW)
    assert r.reading is None and r.decision == "none"


def test_fusion_disagreeing_ocr_passes_without_model_gives_nothing():
    r = fuse_readings(ocr("12450", 0.9), ocr("99999", 0.9), False, None, **KW)
    assert r.reading is None


# ---------------------------------------------------------------------
# validation vs officer
# ---------------------------------------------------------------------

def test_compare_match_within_tolerance():
    assert compare_with_officer(Decimal("12450"), True, 12450.5, 1.0).status == MATCH


def test_compare_mismatch():
    out = compare_with_officer(Decimal("12450"), True, 12550, 1.0)
    assert out.status == MISMATCH and out.difference == Decimal("100")


def test_uncertain_ocr_never_marks_reading_wrong():
    assert compare_with_officer(Decimal("1"), False, 12550, 1.0).status == INCONCLUSIVE
    assert compare_with_officer(None, False, 12550, 1.0, unsupported_format=True).status == UNSUPPORTED


# ---------------------------------------------------------------------
# anomaly rules
# ---------------------------------------------------------------------

def test_negative_consumption():
    findings = detect_consumption_anomalies(900, 1000, [], 3.0, 3)
    assert [f.anomaly_type for f in findings] == ["negative_consumption"]


def test_high_consumption_needs_history():
    assert detect_consumption_anomalies(2000, 1000, [100, 100], 3.0, 3) == []
    findings = detect_consumption_anomalies(2000, 1000, [100, 110, 90], 3.0, 3)
    assert [f.anomaly_type for f in findings] == ["high_consumption"]


def test_normal_consumption_no_anomaly():
    assert detect_consumption_anomalies(1250, 1000, [200, 240, 260], 3.0, 3) == []


def test_missing_baseline_is_not_guessed():
    assert detect_consumption_anomalies(1250, None, [200, 240, 260], 3.0, 3) == []


def test_image_quality_finding():
    assert image_quality_finding("blur", ["x"]).anomaly_type == "image_quality"
    assert image_quality_finding("ok", []) is None
    assert image_quality_finding("mismatch", []) is None


@pytest.mark.parametrize(
    "extracted,conf,expected,result",
    [
        (None, None, "MTR-D-0001", "not_found"),
        ("12345678", 0.95, "MTR-12345678", "match"),
        ("12345678", 0.95, "MTR-87654321", "mismatch"),
        ("12345678", 0.50, "MTR-87654321", "inconclusive"),   # weak OCR is never a mismatch
        ("123", 0.99, "MTR-87654321", "inconclusive"),        # too short to judge
    ],
)
def test_meter_number_check(extracted, conf, expected, result):
    assert check_meter_number(extracted, conf, expected) == result
