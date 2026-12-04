"""
POST /api/v1/ml/read-meter (no database needed: auth dependency overridden).
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import settings
from app.core.security import get_current_user
from app.main import app
from app.services.meter_reader_service import meter_reader_models

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "meter_images"
MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "meter_reader"
needs_models = pytest.mark.skipif(not (MODEL_DIR / "model_registry.json").exists(), reason="meter_reader model files not present")
URL = "/api/v1/ml/read-meter"


def user(role: str) -> dict:
    uid = "22222222-2222-4222-8222-222222222222"
    return {"id": uid, "sub": uid, "email": f"{role}@test", "name": role, "role": role}


@pytest.fixture
def as_role():
    """Authenticate as a role; the real require_role(OFFICER, ADMIN) check still runs."""
    clients = []

    def make(role: str) -> TestClient:
        app.dependency_overrides[get_current_user] = lambda: user(role)
        c = TestClient(app, raise_server_exceptions=False)
        c.__enter__()
        clients.append(c)
        return c
    yield make
    for c in clients:
        c.__exit__(None, None, None)
    app.dependency_overrides.clear()


@pytest.fixture
def client(as_role):
    return as_role("officer")


def post(client, data: bytes, name="m.jpg", ctype="image/jpeg", **form):
    return client.post(URL, files={"file": (name, data, ctype)}, data=form)


@needs_models
def test_read_meter_response_schema(client):
    r = post(client, (FIX / "lcd_clear.jpg").read_bytes(), meter_id="M-1", account_id="A-1",
             metadata='{"captured_at": "2026-11-27T10:00:00+05:30"}')
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"request_id", "meter_id", "account_id", "result"}
    res = body["result"]
    for key in ("success", "reading", "decision", "requires_confirmation", "reasons", "warnings", "display_detected",
                "bbox", "display_type", "meter_type", "quality", "confidence", "detections", "image", "model_version", "processing_ms"):
        assert key in res
    assert res["reading"] == "20252" and res["decision"] == "auto_suggest"
    assert "image" not in body and "file" not in body          # the photo is never echoed back
    assert res["requires_confirmation"] is True
    assert res["confidence"]["calibrated"] is False
    assert set(res["confidence"]) >= {"detector", "reader", "variant_agreement"}
    assert res["model_version"].startswith("metervision-reader")
    assert r.headers.get("X-Request-ID") == body["request_id"]


@needs_models
def test_read_meter_returns_retake_advice_without_probabilities(client):
    res = post(client, (FIX / "lcd_clear.jpg").read_bytes()).json()["result"]
    if res["photo_check"] is None:
        pytest.skip("model set has no classifier")
    assert set(res["photo_check"]) == {"retake", "reasons", "message", "meter_type", "readable"}
    assert res["photo_check"]["retake"] is False and res["photo_check"]["message"] is None
    bad = post(client, (FIX / "no_display.jpg").read_bytes()).json()["result"]
    assert bad["photo_check"]["retake"] is True and bad["photo_check"]["message"]


@needs_models
def test_drum_and_no_display_return_no_reading(client):
    for name in ("drum.jpg", "no_display.jpg"):
        res = post(client, (FIX / name).read_bytes()).json()["result"]
        assert res["reading"] is None and res["decision"] == "manual", name


def test_unsupported_file_type(client):
    assert post(client, b"hello", name="a.txt", ctype="text/plain").status_code == 415
    gif = io.BytesIO()
    Image.new("RGB", (300, 300)).save(gif, "GIF")
    assert post(client, gif.getvalue(), name="a.gif", ctype="image/gif").status_code == 415
    # declared as JPEG but actually a GIF -> format allow-list after real decode
    assert post(client, gif.getvalue(), name="a.jpg", ctype="image/jpeg").status_code == 415


def test_invalid_and_empty_image(client):
    assert post(client, b"not an image at all" * 10).status_code == 422
    assert post(client, b"").status_code == 400


def test_bad_metadata(client):
    assert post(client, b"x", metadata="{not json").status_code == 422


def test_image_too_large(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_IMAGE_SIZE_MB", 1)
    big = b"\xff\xd8" + b"\x00" * (1024 * 1024 + 10)
    r = post(client, big)
    assert r.status_code == 413


def test_model_unavailable_returns_503(client, monkeypatch):
    monkeypatch.setattr(meter_reader_models, "_pipeline", None)
    monkeypatch.setattr(meter_reader_models, "load", lambda: None)
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), "white").save(buf, "JPEG")
    r = post(client, buf.getvalue())
    assert r.status_code == 503
    assert "manually" in r.json()["detail"]["message"]


def test_requires_authentication():
    from app.core.deps import get_supabase
    app.dependency_overrides[get_supabase] = lambda: object()   # no DB: a missing token is rejected first
    try:
        with TestClient(app, raise_server_exceptions=False) as c:
            r = c.post(URL, files={"file": ("m.jpg", b"x", "image/jpeg")})
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 401


def test_health_reports_meter_reader(client):
    assert "meter_reader" in client.get("/health").json()["models"]


@needs_models
@pytest.mark.parametrize("role,status", [("officer", 200), ("admin", 200), ("lcr", 403)])
def test_only_officers_and_admins_may_call(as_role, role, status):
    c = as_role(role)
    r = post(c, (FIX / "lcd_clear.jpg").read_bytes())
    assert r.status_code == status, (role, r.status_code)


def test_old_field_name_is_rejected(client):
    """The upload field is `file` (same as /images/upload)."""
    r = client.post(URL, files={"image": ("m.jpg", b"x", "image/jpeg")})
    assert r.status_code == 422


def test_route_mounted_once_without_double_prefix():
    paths = [r.path for r in app.routes if "read-meter" in getattr(r, "path", "")]
    assert paths == ["/api/v1/ml/read-meter"]
