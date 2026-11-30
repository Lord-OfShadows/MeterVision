"""
Authentication, token types, revocation, roles, and officer scoping.
Runs against a real PostgreSQL schema (see tests/conftest.py).
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import settings
from app.core.security import create_refresh_token, hash_password
from tests.conftest import ADMIN_ID, LCR_ID, OFFICER_ID, auth

# Seed consumer assigned to the seed officer, and one that is not.
ASSIGNED_CONSUMER = "44444444-4444-4444-8444-444444444441"


def _unassigned_consumer(db) -> str:
    row = db.table("consumers").insert(
        {
            "consumer_number": "T-UNASSIGNED",
            "account_number": "T-ACC-UN",
            "consumer_name": "Private Person",
            "address": "Somewhere",
            "meter_number": "T-MTR-UN",
            "meter_type": "digital",
            "previous_reading": 100,
        }
    ).execute().data[0]
    return row["id"]


# ---------------------------------------------------------------------
# Authentication & token types
# ---------------------------------------------------------------------

def test_login_returns_tokens_and_never_logs_password(app_client, db, caplog):
    db.table("users").update({"password_hash": hash_password("Officer@123")}).eq("id", OFFICER_ID).execute()
    caplog.set_level("DEBUG")
    r = app_client.post("/auth/login", json={"email": "officer@pspcl.com", "password": "Officer@123"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["role"] == "officer" and data["access_token"] and data["refresh_token"]
    assert "Officer@123" not in caplog.text


def test_seed_pgcrypto_hash_still_verifies(app_client):
    # seed_data.sql hashes with pgcrypto crypt(..., gen_salt('bf')) -> $2a$
    r = app_client.post("/auth/login", json={"email": "seed.admin@pspcl.com", "password": "Admin@123"})
    assert r.status_code == 200, r.text


def test_login_failures_are_generic(app_client):
    unknown = app_client.post("/auth/login", json={"email": "nobody@pspcl.com", "password": "x"})
    wrong = app_client.post("/auth/login", json={"email": "seed.admin@pspcl.com", "password": "wrong"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"]["message"] == wrong.json()["detail"]["message"]


def test_missing_token_is_401_not_403(app_client):
    r = app_client.get("/readings/")
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"


def test_refresh_token_cannot_be_used_as_access_token(app_client):
    refresh = create_refresh_token(ADMIN_ID, "seed.admin@pspcl.com", "admin", 0)
    r = app_client.get("/users/", headers={"Authorization": f"Bearer {refresh}"})
    assert r.status_code == 401


def test_access_token_cannot_be_used_to_refresh(app_client, admin_h):
    access = admin_h["Authorization"].split()[1]
    r = app_client.post("/auth/refresh", json={"refresh_token": access})
    assert r.status_code == 401


def test_refresh_rotates_tokens(app_client):
    refresh = create_refresh_token(ADMIN_ID, "seed.admin@pspcl.com", "admin", 0)
    r = app_client.post("/auth/refresh", json={"refresh_token": refresh})
    assert r.status_code == 200
    assert r.json()["data"]["access_token"]


def test_expired_and_forged_tokens_rejected(app_client):
    expired = jwt.encode(
        {"sub": ADMIN_ID, "role": "admin", "type": "access", "ver": 0,
         "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        settings.JWT_SECRET, algorithm="HS256",
    )
    forged = jwt.encode(
        {"sub": ADMIN_ID, "role": "admin", "type": "access", "ver": 0,
         "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        "not-the-secret", algorithm="HS256",
    )
    for token in (expired, forged):
        assert app_client.get("/users/", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_deactivated_user_token_stops_working_immediately(app_client, admin_h, officer_h):
    assert app_client.get("/readings/", headers=officer_h).status_code == 200
    r = app_client.delete(f"/users/{OFFICER_ID}", headers=admin_h)
    assert r.status_code == 200
    assert app_client.get("/readings/", headers=officer_h).status_code == 401


def test_role_comes_from_database_not_token(app_client, db):
    # A token that claims "admin" for the officer account is not trusted.
    fake_admin = auth(OFFICER_ID, "admin")
    assert app_client.get("/users/", headers=fake_admin).status_code == 403


def test_password_change_requires_current_password_and_revokes_sessions(app_client, db, admin_h):
    db.table("users").update({"password_hash": hash_password("OldPass@123")}).eq("id", ADMIN_ID).execute()
    bad = app_client.put("/auth/password", headers=admin_h, json={"current_password": "nope", "new_password": "NewPass@123"})
    assert bad.status_code == 401
    ok = app_client.put("/auth/password", headers=admin_h, json={"current_password": "OldPass@123", "new_password": "NewPass@123"})
    assert ok.status_code == 200
    # old token (ver 0) revoked; token_version is now 1
    assert app_client.get("/auth/me", headers=admin_h).status_code == 401
    assert app_client.get("/auth/me", headers=auth(ADMIN_ID, "admin", version=1)).status_code == 200


# ---------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------

def test_public_registration_is_disabled(app_client):
    r = app_client.post("/auth/register", json={
        "name": "Mallory", "email": "mallory@test.com", "password": "Passw0rd!", "role": "admin"})
    assert r.status_code == 403


def test_non_admin_cannot_register_or_create_users(app_client, officer_h, lcr_h):
    body = {"name": "Mallory", "email": "mallory@test.com", "password": "Passw0rd!", "role": "admin"}
    assert app_client.post("/auth/register", json=body, headers=officer_h).status_code == 403
    assert app_client.post("/users/", json=body, headers=lcr_h).status_code == 403


def test_admin_can_create_users_with_roles(app_client, admin_h):
    body = {"name": "New LCR", "email": "New.LCR@Test.com", "password": "Passw0rd!", "role": "lcr"}
    r = app_client.post("/users/", json=body, headers=admin_h)
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "lcr"
    assert r.json()["email"] == "new.lcr@test.com"


def test_public_registration_when_enabled_forces_officer(app_client, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_PUBLIC_REGISTRATION", True)
    r = app_client.post("/auth/register", json={
        "name": "Self", "email": "self@test.com", "password": "Passw0rd!", "role": "admin"})
    assert r.status_code == 201, r.text
    assert r.json()["data"]["role"] == "officer"


def test_forgot_password_is_generic_and_returns_no_token(app_client):
    known = app_client.post("/auth/forgot-password", json={"email": "seed.admin@pspcl.com"})
    unknown = app_client.post("/auth/forgot-password", json={"email": "ghost@pspcl.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"] == unknown.json()["message"]
    assert "token" not in known.text.lower().replace("password reset", "")


def test_reset_password_with_stored_token_is_single_use(app_client, db):
    import hashlib

    token = "t" * 43
    db.table("password_reset_tokens").insert({
        "user_id": OFFICER_ID,
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
    }).execute()
    first = app_client.post("/auth/reset-password", json={"token": token, "new_password": "Brand@New1"})
    second = app_client.post("/auth/reset-password", json={"token": token, "new_password": "Brand@New2"})
    assert first.status_code == 200, first.text
    assert second.status_code == 401
    login = app_client.post("/auth/login", json={"email": "officer@pspcl.com", "password": "Brand@New1"})
    assert login.status_code == 200


# ---------------------------------------------------------------------
# Authorization matrix (endpoint x role)
# ---------------------------------------------------------------------

MATRIX = [
    # method, path, body, {role: expected_status_or_allowed}
    ("GET", "/users/", None, {"admin": 200, "lcr": 403, "officer": 403}),
    ("GET", "/users/officers", None, {"admin": 200, "lcr": 200, "officer": 403}),
    ("GET", "/dashboard", None, {"admin": 200, "lcr": 200, "officer": 403}),
    ("GET", "/anomalies/", None, {"admin": 200, "lcr": 200, "officer": 403}),
    ("GET", "/lcr/", None, {"admin": 200, "lcr": 200, "officer": 403}),
    ("GET", "/audit-logs/", None, {"admin": 200, "lcr": 403, "officer": 403}),
    ("GET", "/assignments/", None, {"admin": 200, "lcr": 403, "officer": 403}),
    ("GET", "/images/", None, {"admin": 200, "lcr": 200, "officer": 403}),
    ("GET", "/consumers/", None, {"admin": 200, "lcr": 200, "officer": 200}),
    ("GET", "/readings/", None, {"admin": 200, "lcr": 200, "officer": 200}),
    ("GET", "/notifications/", None, {"admin": 200, "lcr": 200, "officer": 200}),
    ("GET", "/sync/pending", None, {"admin": 200, "lcr": 200, "officer": 200}),
    ("POST", "/sync/retry-failed", None, {"admin": 200, "lcr": 403, "officer": 403}),
    ("POST", "/readings/bulk-assign", {"reading_ids": ["55555555-5555-4555-8555-555555555551"],
                                        "assigned_to": OFFICER_ID}, {"admin": 200, "lcr": 403, "officer": 403}),
    ("POST", "/consumers/", {"consumer_number": "M-1", "account_number": "M-A1", "consumer_name": "N",
                             "address": "A", "meter_number": "M-M1", "meter_type": "digital"},
     {"admin": 201, "lcr": 403, "officer": 403}),
    ("DELETE", f"/consumers/{ASSIGNED_CONSUMER}", None, {"admin": 200, "lcr": 403, "officer": 403}),
    ("POST", "/ocr/save", {"reading_id": "55555555-5555-4555-8555-555555555551", "status": "failed"},
     {"admin": 200, "lcr": 403, "officer": 403}),
]

ROLE_HEADERS = {
    "admin": lambda: auth(ADMIN_ID, "admin"),
    "lcr": lambda: auth(LCR_ID, "lcr"),
    "officer": lambda: auth(OFFICER_ID, "officer"),
}


@pytest.mark.parametrize("method,path,body,expected", MATRIX, ids=[f"{m} {p}" for m, p, _, _ in MATRIX])
@pytest.mark.parametrize("role", ["admin", "lcr", "officer"])
def test_authorization_matrix(app_client, method, path, body, expected, role):
    r = app_client.request(method, path, json=body, headers=ROLE_HEADERS[role]())
    assert r.status_code == expected[role], f"{role} {method} {path}: {r.status_code} {r.text[:200]}"


@pytest.mark.parametrize("method,path", [(m, p) for m, p, _, _ in MATRIX])
def test_every_matrix_endpoint_requires_authentication(app_client, method, path):
    assert app_client.request(method, path, json={}).status_code == 401


# ---------------------------------------------------------------------
# Officer scoping (consumer PII and readings)
# ---------------------------------------------------------------------

def test_officer_sees_only_assigned_consumers(app_client, db, officer_h, admin_h):
    other = _unassigned_consumer(db)
    officer_ids = {c["id"] for c in app_client.get("/consumers/?page_size=100", headers=officer_h).json()}
    admin_ids = {c["id"] for c in app_client.get("/consumers/?page_size=100", headers=admin_h).json()}
    assert other in admin_ids and other not in officer_ids
    assert app_client.get(f"/consumers/{other}", headers=officer_h).status_code == 404
    search = app_client.post("/consumers/search", json={"consumer_name": "Private"}, headers=officer_h)
    assert search.status_code == 200 and search.json() == []


def test_officer_cannot_submit_for_unassigned_consumer(app_client, db, officer_h):
    other = _unassigned_consumer(db)
    r = app_client.post("/readings/create", headers=officer_h, json={
        "consumer_id": other, "reading_value": 150, "captured_at": datetime.now(timezone.utc).isoformat()})
    assert r.status_code == 403


def test_officer_sees_only_own_readings(app_client, db, officer_h, admin_h):
    # second officer with a reading of their own
    other_officer = db.table("users").insert({"name": "Other Officer", "email": "other.officer@test",
                                              "password_hash": "x", "role": "officer"}).execute().data[0]["id"]
    db.table("officer_assignments").insert({"officer_id": other_officer, "consumer_id": ASSIGNED_CONSUMER}).execute()
    r = app_client.post("/readings/create", headers=auth(other_officer, "officer"), json={
        "consumer_id": ASSIGNED_CONSUMER, "reading_value": 13000,
        "captured_at": datetime.now(timezone.utc).isoformat()})
    assert r.status_code == 201, r.text
    foreign = r.json()["id"]

    mine = app_client.get("/readings/?page_size=100", headers=officer_h).json()
    assert all(x["officer_id"] == OFFICER_ID for x in mine)
    assert app_client.get(f"/readings/{foreign}", headers=officer_h).status_code == 404
    assert app_client.get(f"/readings/{foreign}/details", headers=officer_h).status_code == 404
    assert app_client.get(f"/readings/{foreign}", headers=admin_h).status_code == 200


def test_officer_cannot_approve_or_change_status(app_client, officer_h):
    reading = "55555555-5555-4555-8555-555555555552"
    assert app_client.post(f"/readings/{reading}/approve", json={}, headers=officer_h).status_code == 403
    assert app_client.post(f"/readings/{reading}/reject", json={}, headers=officer_h).status_code == 403


def test_notifications_are_private(app_client, db, officer_h, lcr_h):
    note = db.table("notifications").insert({"user_id": LCR_ID, "title": "t", "message": "m",
                                             "notification_type": "system"}).execute().data[0]
    assert app_client.put(f"/notifications/{note['id']}", json={"is_read": True}, headers=officer_h).status_code == 404
    assert app_client.put(f"/notifications/{note['id']}", json={"is_read": True}, headers=lcr_h).status_code == 200


def test_invalid_uuid_is_422_not_500(app_client, admin_h):
    assert app_client.get("/readings/not-a-uuid", headers=admin_h).status_code == 422
