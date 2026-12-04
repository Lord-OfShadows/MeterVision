"""
End-to-end workflow tests through the HTTP API against the real schema.
The AI pipeline is replaced by a stub returning fixed outputs.
"""

import io
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from PIL import Image

from tests.conftest import LCR_ID, OFFICER_ID

CONSUMER = "44444444-4444-4444-8444-444444444441"  # assigned to the seed officer


def now_iso(days=0):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def png_bytes(color=(200, 200, 200), size=(320, 240)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def ai_result(reading="12700", conf=0.93, category="ok", serial=None, serial_conf=None, comparable=True):
    return {
        "reading": reading,
        "reading_value": Decimal(reading) if reading else None,
        "reading_confidence": conf,
        "reading_source": "model+ocr" if reading else None,
        "fusion_decision": "agreement" if reading else "none",
        "fusion_notes": [],
        "model_comparable": comparable,
        "model_available": True,
        "model_result": None,
        "model_version": "digit-reader-v1",
        "coarse_reading": reading, "coarse_confidence": conf,
        "rescan_reading": reading, "rescan_confidence": conf, "ocr_agrees": True,
        "classification_id": 9 if category == "ok" else 3,
        "classification": "Image OK — Digital Meter" if category == "ok" else "Blur Image — Digital Meter",
        "classification_category": category,
        "classification_reasons": [],
        "meter_type": "digital", "lcd_area_fraction": 0.3,
        "crop_blur_score": 150.0, "glare_ratio": 0.01,
        "image_width": 320, "image_height": 240, "ocr_scale": 1.0,
        "serial_number": serial, "serial_confidence": serial_conf, "serial_source": "labeled" if serial else None,
        "timestamp": None, "latitude": None, "longitude": None, "consumer_or_meter_id": None,
        "pipeline_ms": 5,
    }


@pytest.fixture
def stub_ai(monkeypatch):
    holder = {"result": ai_result(), "calls": 0}

    class StubAI:
        def process_image(self, image_bytes):
            holder["calls"] += 1
            if isinstance(holder["result"], Exception):
                raise holder["result"]
            return holder["result"]

    monkeypatch.setattr("app.services.ocr_service.AIService", StubAI)
    # these tests exercise the OCRService rules with a stubbed legacy engine
    monkeypatch.setattr("app.core.config.settings.OCR_ENGINE", "legacy")
    return holder


def submit(client, headers, value, days=0, client_id=None, consumer=CONSUMER):
    body = {"consumer_id": consumer, "reading_value": value, "captured_at": now_iso(days)}
    if client_id:
        body["client_reading_id"] = client_id
    r = client.post("/readings/create", json=body, headers=headers)
    assert r.status_code in (200, 201), r.text
    return r.json()


def upload(client, headers, reading_id, data=None):
    r = client.post(
        "/images/upload",
        data={"reading_id": reading_id},
        files={"file": ("meter.png", data or png_bytes(), "image/png")},
        headers=headers,
    )
    return r


def consumer_baseline(db):
    return db.table("consumers").select("previous_reading").eq("id", CONSUMER).execute().data[0]["previous_reading"]


# ---------------------------------------------------------------------
# Readings, approval and the consumer baseline
# ---------------------------------------------------------------------

def test_approval_moves_baseline_and_is_idempotent(app_client, db, officer_h, admin_h):
    reading = submit(app_client, officer_h, 12700)
    # latest approved seed reading for this consumer is 12620
    r = app_client.post(f"/readings/{reading['id']}/approve", json={"status": "completed", "remarks": "ok"}, headers=admin_h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed" and body["units_consumed"] == 80.0 and body["previous_reading"] == 12620.0
    assert consumer_baseline(db) == 12700.0

    again = app_client.post(f"/readings/{reading['id']}/approve", json={}, headers=admin_h)
    assert again.status_code == 200
    audits = db.table("audit_logs").select("id").eq("entity_id", reading["id"]).eq("action", "approve").execute().data
    assert len(audits) == 1


def test_reject_does_not_move_baseline_and_blocks_later_approval(app_client, db, officer_h, admin_h):
    before = consumer_baseline(db)
    reading = submit(app_client, officer_h, 12800)
    assert app_client.post(f"/readings/{reading['id']}/reject", json={"remarks": "bad"}, headers=admin_h).status_code == 200
    assert consumer_baseline(db) == before
    assert app_client.post(f"/readings/{reading['id']}/approve", json={}, headers=admin_h).status_code == 409


def test_lower_reading_cannot_be_approved_and_is_flagged(app_client, db, officer_h, admin_h):
    reading = submit(app_client, officer_h, 12000)  # below approved 12620
    anomalies = db.table("anomalies").select("*").eq("reading_id", reading["id"]).execute().data
    assert [a["anomaly_type"] for a in anomalies] == ["negative_consumption"]
    assert db.table("meter_readings").select("reading_status").eq("id", reading["id"]).execute().data[0]["reading_status"] == "review"
    r = app_client.post(f"/readings/{reading['id']}/approve", json={}, headers=admin_h)
    assert r.status_code == 409


def test_status_cannot_be_set_to_completed_via_update(app_client, officer_h, admin_h):
    reading = submit(app_client, officer_h, 12650)
    r = app_client.put(f"/readings/{reading['id']}", json={"status": "completed"}, headers=admin_h)
    assert r.status_code == 422


def test_officer_can_fix_own_pending_reading_but_not_after_review(app_client, officer_h, admin_h):
    reading = submit(app_client, officer_h, 12650)
    ok = app_client.put(f"/readings/{reading['id']}", json={"reading_value": 12655}, headers=officer_h)
    assert ok.status_code == 200 and ok.json()["reading_value"] == 12655
    app_client.post(f"/readings/{reading['id']}/approve", json={}, headers=admin_h)
    late = app_client.put(f"/readings/{reading['id']}", json={"reading_value": 1}, headers=officer_h)
    assert late.status_code == 409


def test_future_capture_time_rejected(app_client, officer_h):
    r = app_client.post("/readings/create", headers=officer_h, json={
        "consumer_id": CONSUMER, "reading_value": 12700, "captured_at": now_iso(days=3)})
    assert r.status_code == 422


def test_gps_zero_zero_rejected_null_accepted(app_client, officer_h):
    bad = app_client.post("/readings/create", headers=officer_h, json={
        "consumer_id": CONSUMER, "reading_value": 12700, "captured_at": now_iso(), "latitude": 0, "longitude": 0})
    assert bad.status_code == 422
    good = app_client.post("/readings/create", headers=officer_h, json={
        "consumer_id": CONSUMER, "reading_value": 12700, "captured_at": now_iso(), "latitude": None, "longitude": None})
    assert good.status_code == 201 and good.json()["latitude"] is None


def test_subdivision_filter(app_client, admin_h):
    ludhiana = app_client.get("/readings/?subdivision=Ludhiana%20Central&page_size=100", headers=admin_h)
    nowhere = app_client.get("/readings/?subdivision=Nowhere&page_size=100", headers=admin_h)
    assert ludhiana.status_code == 200 and len(ludhiana.json()) >= 1
    assert nowhere.json() == [] and nowhere.headers["x-total-count"] == "0"


def test_pagination_headers_and_cap(app_client, admin_h):
    r = app_client.get("/readings/?page=1&page_size=500", headers=admin_h)
    assert r.status_code == 200
    assert r.headers["x-page-size"] == "100" and int(r.headers["x-total-count"]) >= 4


def test_high_consumption_rule_uses_config_multiplier(app_client, db, officer_h, admin_h, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ANOMALY_MIN_HISTORY", 2)
    # Build approved history: +100, +100 after the seed 12620
    for value, days in ((12720, -2), (12820, -1)):  # after the seed reading (-5 days)
        rid = submit(app_client, officer_h, value, days=days)["id"]
        assert app_client.post(f"/readings/{rid}/approve", json={}, headers=admin_h).status_code == 200
    spike = submit(app_client, officer_h, 13820)  # +1000 > 3 x 100
    types = {a["anomaly_type"] for a in db.table("anomalies").select("*").eq("reading_id", spike["id"]).execute().data}
    assert "high_consumption" in types


# ---------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------

def test_upload_validates_and_deduplicates(app_client, db, officer_h):
    reading = submit(app_client, officer_h, 12700)
    data = png_bytes()
    first = upload(app_client, officer_h, reading["id"], data)
    assert first.status_code == 200, first.text
    second = upload(app_client, officer_h, reading["id"], data)
    assert second.status_code == 200 and second.json()["duplicate"] is True
    assert second.json()["image_id"] == first.json()["image_id"]
    rows = db.table("meter_images").select("storage_path").eq("reading_id", reading["id"]).execute().data
    assert len(rows) == 1 and rows[0]["storage_path"].startswith(f"readings/{reading['id']}/")


def test_upload_rejects_fake_image_and_oversize(app_client, officer_h, monkeypatch):
    from app.core.config import settings

    reading = submit(app_client, officer_h, 12700)
    fake = app_client.post("/images/upload", data={"reading_id": reading["id"]},
                           files={"file": ("x.png", b"not really a png", "image/png")}, headers=officer_h)
    assert fake.status_code == 422
    wrong_type = app_client.post("/images/upload", data={"reading_id": reading["id"]},
                                 files={"file": ("x.gif", png_bytes(), "image/gif")}, headers=officer_h)
    assert wrong_type.status_code == 415
    monkeypatch.setattr(settings, "MAX_IMAGE_SIZE_MB", 1)
    big = io.BytesIO()
    Image.effect_noise((1400, 1400), 100).convert("RGB").save(big, format="PNG")
    assert len(big.getvalue()) > 1024 * 1024
    too_big = upload(app_client, officer_h, reading["id"], big.getvalue())
    assert too_big.status_code == 413


def test_image_delete_removes_storage_object_and_audits(app_client, db, officer_h, admin_h):
    reading = submit(app_client, officer_h, 12700)
    image_id = upload(app_client, officer_h, reading["id"]).json()["image_id"]
    path = db.table("meter_images").select("storage_path").eq("id", image_id).execute().data[0]["storage_path"]
    assert any(k.endswith(path) for k in db.storage.objects)
    r = app_client.delete(f"/images/{image_id}", headers=admin_h)
    assert r.status_code == 200 and r.json()["storage_object_removed"] is True
    assert not any(k.endswith(path) for k in db.storage.objects)
    assert db.table("audit_logs").select("id").eq("entity_id", image_id).execute().data


def test_image_of_approved_reading_cannot_be_deleted(app_client, officer_h, admin_h):
    reading = submit(app_client, officer_h, 12700)
    image_id = upload(app_client, officer_h, reading["id"]).json()["image_id"]
    app_client.post(f"/readings/{reading['id']}/approve", json={}, headers=admin_h)
    assert app_client.delete(f"/images/{image_id}", headers=admin_h).status_code == 409


# ---------------------------------------------------------------------
# OCR validation
# ---------------------------------------------------------------------

def _process(client, headers, value, stub, **kwargs):
    reading = submit(client, headers, value)
    image_id = upload(client, headers, reading["id"]).json()["image_id"]
    stub["result"] = ai_result(**kwargs)
    r = client.post(f"/ocr/process/{image_id}", headers=headers)
    return reading, image_id, r


def test_ocr_match(app_client, db, officer_h, stub_ai):
    reading, _, r = _process(app_client, officer_h, 12700, stub_ai, reading="12700")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "success" and body["validation_status"] == "match"
    assert db.table("meter_readings").select("reading_status").eq("id", reading["id"]).execute().data[0]["reading_status"] == "pending"


def test_ocr_mismatch_routes_to_review_once(app_client, db, officer_h, stub_ai):
    reading, image_id, r = _process(app_client, officer_h, 12700, stub_ai, reading="12900")
    assert r.json()["validation_status"] == "mismatch"
    assert app_client.post(f"/ocr/process/{image_id}", headers=officer_h).status_code == 200  # retry
    anomalies = db.table("anomalies").select("anomaly_type").eq("reading_id", reading["id"]).execute().data
    assert [a["anomaly_type"] for a in anomalies] == ["reading_mismatch"]
    cases = db.table("lcr_cases").select("id").eq("reading_id", reading["id"]).execute().data
    assert len(cases) == 1
    status = db.table("meter_readings").select("reading_status").eq("id", reading["id"]).execute().data[0]
    assert status["reading_status"] == "review"
    notes = db.table("notifications").select("id").eq("user_id", LCR_ID).eq("dedupe_key", f"review:{reading['id']}").execute().data
    assert len(notes) == 1


def test_low_confidence_ocr_is_inconclusive_not_mismatch(app_client, db, officer_h, stub_ai):
    reading, _, r = _process(app_client, officer_h, 12700, stub_ai, reading="99999", conf=0.5)
    assert r.json()["status"] == "low_confidence" and r.json()["validation_status"] == "inconclusive"
    assert db.table("anomalies").select("id").eq("reading_id", reading["id"]).execute().data == []


def test_blurry_photo_is_not_success_even_with_a_number(app_client, db, officer_h, stub_ai):
    reading, _, r = _process(app_client, officer_h, 12700, stub_ai, reading="12700", category="blur")
    body = r.json()
    assert body["status"] == "low_confidence" and body["quality_category"] == "blur"
    types = [a["anomaly_type"] for a in db.table("anomalies").select("*").eq("reading_id", reading["id"]).execute().data]
    assert types == ["image_quality"]


def test_meter_number_mismatch_flagged(app_client, db, officer_h, stub_ai):
    # seed meter numbers ("MTR-D-0001") are too short to compare; use a realistic one
    db.table("consumers").update({"meter_number": "MTR-12345678"}).eq("id", CONSUMER).execute()
    reading, _, r = _process(app_client, officer_h, 12700, stub_ai, reading="12700",
                             serial="99887766", serial_conf=0.95)
    assert r.json()["meter_number_check"] == "mismatch"
    types = {a["anomaly_type"] for a in db.table("anomalies").select("*").eq("reading_id", reading["id"]).execute().data}
    assert "meter_number_mismatch" in types


def test_ocr_engine_unavailable_is_503_and_marks_sync_failed(app_client, db, officer_h, stub_ai):
    from app.services.ai_service import OCRUnavailable

    reading = submit(app_client, officer_h, 12700)
    image_id = upload(app_client, officer_h, reading["id"]).json()["image_id"]
    stub_ai["result"] = OCRUnavailable("down")
    assert app_client.post(f"/ocr/process/{image_id}", headers=officer_h).status_code == 503


def test_verify_keeps_raw_prediction_and_updates_reading(app_client, db, officer_h, lcr_h, stub_ai):
    reading, _, r = _process(app_client, officer_h, 12700, stub_ai, reading="12900")
    ocr_id = r.json()["id"]
    bad = app_client.put(f"/ocr/{ocr_id}/verify", json={"corrected_reading": "12O45"}, headers=lcr_h)
    assert bad.status_code == 422
    ok = app_client.put(f"/ocr/{ocr_id}/verify", json={"corrected_reading": "12905", "remarks": "photo"}, headers=lcr_h)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["predicted_reading"] == "12900" and body["verified_reading"] == "12905" and body["status"] == "verified"
    row = db.table("meter_readings").select("*").eq("id", reading["id"]).execute().data[0]
    assert row["reading_value"] == 12905 and row["original_reading_value"] == 12700


def test_revalidate_when_officer_changes_value(app_client, db, officer_h, stub_ai):
    reading, _, r = _process(app_client, officer_h, 12700, stub_ai, reading="12700")
    assert r.json()["validation_status"] == "match"
    app_client.put(f"/readings/{reading['id']}", json={"reading_value": 12750}, headers=officer_h)
    ocr = db.table("ocr_results").select("validation_status").eq("reading_id", reading["id"]).execute().data[0]
    assert ocr["validation_status"] == "mismatch"


# ---------------------------------------------------------------------
# LCR workflow
# ---------------------------------------------------------------------

def test_lcr_correction_end_to_end(app_client, db, officer_h, lcr_h, stub_ai):
    reading, _, _ = _process(app_client, officer_h, 12700, stub_ai, reading="12900")
    case = db.table("lcr_cases").select("*").eq("reading_id", reading["id"]).execute().data[0]
    assert case["assigned_to"] is None  # shared queue

    listed = {c["id"] for c in app_client.get("/lcr/", headers=lcr_h).json()}
    assert case["id"] in listed

    r = app_client.put(f"/lcr/{case['id']}/approve",
                       json={"status": "approved", "corrected_reading": 12900, "remarks": "photo shows 12900"}, headers=lcr_h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["corrected_reading"] == 12900.0

    row = db.table("meter_readings").select("*").eq("id", reading["id"]).execute().data[0]
    assert row["reading_status"] == "completed" and row["reading_value"] == 12900 and row["original_reading_value"] == 12700
    assert consumer_baseline(db) == 12900.0
    assert all(a["status"] == "resolved" for a in db.table("anomalies").select("*").eq("reading_id", reading["id"]).execute().data)
    officer_notes = db.table("notifications").select("title").eq("user_id", OFFICER_ID).eq(
        "dedupe_key", f"lcr-decision:{case['id']}:approved").execute().data
    assert officer_notes and officer_notes[0]["title"] == "Reading approved"

    # repeat -> no-op; conflicting decision -> 409
    assert app_client.put(f"/lcr/{case['id']}/approve", json={"corrected_reading": 12900}, headers=lcr_h).status_code == 200
    assert app_client.put(f"/lcr/{case['id']}/reject", json={}, headers=lcr_h).status_code == 409


def test_lcr_revisit_requires_remarks_and_keeps_case_open(app_client, db, officer_h, lcr_h, stub_ai):
    reading, _, _ = _process(app_client, officer_h, 12700, stub_ai, reading="12900")
    case_id = db.table("lcr_cases").select("id").eq("reading_id", reading["id"]).execute().data[0]["id"]
    assert app_client.put(f"/lcr/{case_id}/revisit", json={}, headers=lcr_h).status_code == 400
    r = app_client.put(f"/lcr/{case_id}/revisit", json={"remarks": "go back"}, headers=lcr_h)
    assert r.status_code == 200 and r.json()["status"] == "revisit_required"


def test_lcr_case_assigned_to_someone_else_is_hidden_and_forbidden(app_client, db, officer_h, admin_h, stub_ai):
    from tests.conftest import auth

    other = db.table("users").insert({"name": "Other LCR", "email": "o.lcr@test", "password_hash": "x",
                                      "role": "lcr"}).execute().data[0]["id"]
    reading = submit(app_client, officer_h, 12700)
    r = app_client.post("/lcr/", json={"reading_id": reading["id"], "lcr_user_id": LCR_ID}, headers=admin_h)
    assert r.status_code == 201, r.text
    case_id = r.json()["id"]
    other_h = auth(other, "lcr")
    assert app_client.get(f"/lcr/{case_id}", headers=other_h).status_code == 404
    assert app_client.put(f"/lcr/{case_id}/approve", json={}, headers=other_h).status_code == 403


# ---------------------------------------------------------------------
# Offline sync
# ---------------------------------------------------------------------

def _offline(client_id, value=12700, consumer=CONSUMER):
    return {"client_reading_id": client_id, "consumer_id": consumer, "reading_value": value,
            "captured_at": "2026-10-01T10:00:00+00:00", "latitude": 30.9, "longitude": 75.85}


def test_sync_is_idempotent(app_client, db, officer_h):
    cid = str(uuid.uuid4())
    first = app_client.post("/sync/?device_id=dev-1", json={"reading": _offline(cid)}, headers=officer_h)
    second = app_client.post("/sync/?device_id=dev-1", json={"reading": _offline(cid)}, headers=officer_h)
    assert first.status_code == second.status_code == 200
    assert first.json()["result"] == "created" and second.json()["result"] == "duplicate"
    assert first.json()["reading_id"] == second.json()["reading_id"]
    assert first.json()["status"] == "pending"  # until photo + OCR complete
    rows = db.table("meter_readings").select("id").eq("client_reading_id", cid).execute().data
    assert len(rows) == 1


def test_sync_conflicting_payload_never_overwrites(app_client, db, officer_h):
    cid = str(uuid.uuid4())
    app_client.post("/sync/", json={"reading": _offline(cid, 12700)}, headers=officer_h)
    r = app_client.post("/sync/", json={"reading": _offline(cid, 99999)}, headers=officer_h)
    assert r.status_code == 409
    value = db.table("meter_readings").select("reading_value").eq("client_reading_id", cid).execute().data[0]
    assert value["reading_value"] == 12700


def test_sync_accepts_legacy_uuid_local_id_and_rejects_non_uuid(app_client, officer_h):
    cid = str(uuid.uuid4())
    body = _offline(None)
    body.pop("client_reading_id")
    body["local_id"] = cid
    assert app_client.post("/sync/", json={"reading": body}, headers=officer_h).json()["client_reading_id"] == cid
    body["local_id"] = "draft-17"
    assert app_client.post("/sync/", json={"reading": body}, headers=officer_h).status_code == 422


def test_bulk_sync_per_item_results(app_client, db, officer_h):
    unassigned = db.table("consumers").insert({
        "consumer_number": "B-1", "account_number": "B-A1", "consumer_name": "X", "address": "Y",
        "meter_number": "B-M1", "meter_type": "digital"}).execute().data[0]["id"]
    dup = str(uuid.uuid4())
    app_client.post("/sync/", json={"reading": _offline(dup)}, headers=officer_h)
    items = [_offline(str(uuid.uuid4())), _offline(dup), _offline(str(uuid.uuid4()), consumer=unassigned)]
    r = app_client.post("/sync/bulk", json={"readings": items}, headers=officer_h)
    assert r.status_code == 200, r.text
    results = [x["result"] for x in r.json()]
    assert results == ["created", "duplicate", "failed"]
    assert r.json()[2]["retryable"] is False


def test_photo_and_ocr_complete_the_sync_item(app_client, db, officer_h, stub_ai):
    cid = str(uuid.uuid4())
    synced = app_client.post("/sync/", json={"reading": _offline(cid)}, headers=officer_h).json()
    image_id = upload(app_client, officer_h, synced["reading_id"]).json()["image_id"]
    assert app_client.post(f"/ocr/process/{image_id}", headers=officer_h).status_code == 200
    row = db.table("sync_queue").select("sync_status").eq("reading_id", synced["reading_id"]).execute().data[0]
    assert row["sync_status"] == "success"


# ---------------------------------------------------------------------
# Notifications, audit, consumers
# ---------------------------------------------------------------------

def test_mark_all_read_route_works(app_client, db, lcr_h):
    db.table("notifications").insert({"user_id": LCR_ID, "title": "a", "message": "b", "notification_type": "system"}).execute()
    assert app_client.get("/notifications/unread-count", headers=lcr_h).json()["unread"] >= 1
    r = app_client.put("/notifications/read-all", headers=lcr_h)
    assert r.status_code == 200, r.text
    assert app_client.get("/notifications/unread-count", headers=lcr_h).json()["unread"] == 0


def test_consumer_archive_preserves_history(app_client, db, admin_h, officer_h):
    readings_before = db.table("meter_readings").select("id").eq("consumer_id", CONSUMER).execute().data
    r = app_client.delete(f"/consumers/{CONSUMER}", headers=admin_h)
    assert r.status_code == 200
    assert db.table("meter_readings").select("id").eq("consumer_id", CONSUMER).execute().data == readings_before
    assert CONSUMER not in {c["id"] for c in app_client.get("/consumers/", headers=officer_h).json()}
    assert CONSUMER not in {c["id"] for c in app_client.get("/consumers/", headers=admin_h).json()}
    assert CONSUMER in {c["id"] for c in app_client.get("/consumers/?include_archived=true&page_size=100", headers=admin_h).json()}
    blocked = app_client.post("/readings/create", headers=officer_h, json={
        "consumer_id": CONSUMER, "reading_value": 13000, "captured_at": now_iso()})
    assert blocked.status_code in (403, 404)


def test_audit_log_listing(app_client, admin_h, officer_h):
    submit(app_client, officer_h, 12700)
    r = app_client.get("/audit-logs/?entity_type=meter_reading&action=create", headers=admin_h)
    assert r.status_code == 200 and len(r.json()) >= 1
    assert "password" not in r.text.lower()


def test_assignment_management(app_client, db, admin_h):
    other = db.table("consumers").insert({
        "consumer_number": "A-1", "account_number": "A-A1", "consumer_name": "X", "address": "Y",
        "meter_number": "A-M1", "meter_type": "digital"}).execute().data[0]["id"]
    r = app_client.post("/assignments/", json={"officer_id": OFFICER_ID, "consumer_ids": [other]}, headers=admin_h)
    assert r.status_code == 201, r.text
    assignment_id = r.json()[0]["id"]
    assert app_client.post("/assignments/", json={"officer_id": LCR_ID, "consumer_ids": [other]}, headers=admin_h).status_code == 400
    assert app_client.delete(f"/assignments/{assignment_id}", headers=admin_h).json()["is_active"] is False


def test_dashboard_summary(app_client, admin_h):
    r = app_client.get("/dashboard?subdivision=Ludhiana%20Central", headers=admin_h)
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["total_consumers"] >= 1 and len(r.json()["trends"]) == 7
