"""
POST /ocr/process/{image_id} with OCR_ENGINE=meter_reader: the post-submit
photo check runs the real detector + reader on real (masked) meter photos.
"""

from pathlib import Path

import pytest

from tests.api.test_workflows import submit

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "meter_images"


@pytest.fixture
def real_engine(monkeypatch):
    from app.services.meter_reader_service import meter_reader_models

    monkeypatch.setattr("app.core.config.settings.OCR_ENGINE", "meter_reader")
    if meter_reader_models.load() is None:
        pytest.skip("meter reader models not available")


def _check(client, headers, value, photo):
    reading = submit(client, headers, value)
    data = (FIX / photo).read_bytes()
    r = client.post("/images/upload", data={"reading_id": reading["id"]},
                    files={"file": (photo, data, "image/jpeg")}, headers=headers)
    assert r.status_code in (200, 201), r.text
    image_id = r.json()["image_id"]
    res = client.post(f"/ocr/process/{image_id}", headers=headers)
    assert res.status_code == 200, res.text
    return reading, res.json()


def _anomalies(db, reading_id):
    return {a["anomaly_type"] for a in db.table("anomalies").select("*").eq("reading_id", reading_id).execute().data}


def test_clear_lcd_matches_officer_value(app_client, db, officer_h, real_engine):
    reading, body = _check(app_client, officer_h, 20252, "lcd_clear.jpg")
    assert body["status"] == "success"
    assert body["predicted_reading"] == "20252"
    assert body["validation_status"] == "match"
    assert body["quality_category"] == "ok"
    assert body["reading_source"] == "meter_reader"
    assert body["raw_output"]["decision"] == "auto_suggest"
    assert body["classification"] == "Image OK — Digital Meter"
    assert body["raw_output"]["class_basis"] == "validated_match"
    assert "reading_mismatch" not in _anomalies(db, reading["id"])
    # the officer's value is untouched
    row = db.table("meter_readings").select("reading_value").eq("id", reading["id"]).execute().data[0]
    assert float(row["reading_value"]) == 20252.0


def test_clear_lcd_with_wrong_officer_value_is_flagged(app_client, db, officer_h, real_engine):
    reading, body = _check(app_client, officer_h, 20952, "lcd_clear.jpg")
    assert body["validation_status"] == "mismatch"
    assert body["classification"] == "Reading Mismatch — Digital Meter"
    assert "reading_mismatch" in _anomalies(db, reading["id"])
    row = db.table("meter_readings").select("reading_value").eq("id", reading["id"]).execute().data[0]
    assert float(row["reading_value"]) == 20952.0


def test_faint_lcd_is_inconclusive_not_mismatch(app_client, db, officer_h, real_engine):
    # needs_confirmation: the candidate is kept for the reviewer but never flags the officer
    reading, body = _check(app_client, officer_h, 99999, "lcd_faint.jpg")
    assert body["status"] == "low_confidence"
    assert body["predicted_reading"] == "13246"
    assert body["validation_status"] == "inconclusive"
    assert body["quality_category"] == "mismatch"
    assert body["classification"] is None          # can't be judged: no 9-class label
    assert "reading_mismatch" not in _anomalies(db, reading["id"])


def test_faint_lcd_agreeing_with_officer_is_image_ok(app_client, db, officer_h, real_engine):
    reading, body = _check(app_client, officer_h, 13246, "lcd_faint.jpg")
    assert body["status"] == "low_confidence"                     # blind read not trusted on its own...
    assert body["classification"] == "Image OK — Digital Meter"   # ...but the photo shows the typed value
    if body["raw_output"].get("verify_upgraded"):                 # models with verify (madhav_model)
        assert body["validation_status"] == "match"
        assert body["raw_output"]["class_basis"] == "verified_by_photo"
        assert body["raw_output"]["verify"]["accepted"] is True
    else:
        assert body["validation_status"] == "inconclusive"
        assert body["raw_output"]["class_basis"] == "exact_agreement"


def test_verify_never_accepts_a_wrong_officer_value(app_client, db, officer_h, real_engine):
    # faint LCD shows 13246; the officer typed something else -> verify must not accept it,
    # and because the blind read was not confident it is inconclusive, not a mismatch
    reading, body = _check(app_client, officer_h, 13046, "lcd_faint.jpg")
    assert body["validation_status"] == "inconclusive"
    assert body["raw_output"].get("verify_upgraded") is None
    if body["raw_output"].get("verify") is not None:
        assert body["raw_output"]["verify"]["accepted"] is False
    assert "reading_mismatch" not in _anomalies(db, reading["id"])


def test_drum_is_unsupported(app_client, db, officer_h, real_engine):
    reading, body = _check(app_client, officer_h, 12700, "drum.jpg")
    assert body["predicted_reading"] is None
    assert body["validation_status"] == "unsupported"
    assert body["meter_type"] == "electromechanical"
    assert body["classification"] is None
    assert "image_quality" not in _anomalies(db, reading["id"])


def test_blurry_photo_gets_quality_note(app_client, db, officer_h, real_engine):
    reading, body = _check(app_client, officer_h, 12700, "lcd_blurry.jpg")
    assert body["quality_category"] == "blur"
    assert body["classification"] == "Blur Image — Digital Meter"
    assert body["validation_status"] == "inconclusive"
    assert "image_quality" in _anomalies(db, reading["id"])

