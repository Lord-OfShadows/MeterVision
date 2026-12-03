"""
AI-suggestion feedback (migration 017) through the real API and schema.

Guarantees checked here:
  * reading_value stays authoritative; units / approval / baseline ignore feedback
  * older clients (no ai_feedback) keep working; invalid feedback never blocks a reading
  * offline retries: first write wins, one row per reading
  * only the submitting officer's reading can get feedback
  * the reading-detail endpoint exposes it, the reading list does not
  * meter_readings has no new columns; no image or personal data is stored
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import ADMIN_ID, OFFICER_ID

CONSUMER = "44444444-4444-4444-8444-444444444441"   # assigned to the seed officer; latest approved 12620
MODEL = "metervision-reader-2026.11-det_r2-reader_r2"


def now_iso(days=0):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def fb(outcome="accepted", suggested="12700", decision="auto_suggest", **extra):
    body = {"outcome": outcome, "decision": decision, "suggested_reading": suggested, "model_version": MODEL,
            "display_type": "lit_lcd", "reasons": [], "detector_confidence": 0.7322,
            "reader_confidence": 0.9998, "variant_agreement": 1.0}
    body.update(extra)
    return body


def sync(client, headers, value, feedback=None, client_id=None, captured=None):
    reading = {"client_reading_id": client_id or str(uuid.uuid4()), "consumer_id": CONSUMER,
               "reading_value": value, "captured_at": captured or now_iso(), "latitude": 30.35, "longitude": 76.37}
    if feedback is not None:
        reading["ai_feedback"] = feedback
    r = client.post("/sync/", json={"reading": reading}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json(), reading


def rows(db, reading_id):
    return db.table("reading_ai_feedback").select("*").eq("reading_id", reading_id).execute().data


# ---------------------------------------------------------------- storage & authority
def test_feedback_is_stored_separately_and_reading_is_unchanged(app_client, db, officer_h):
    plain, _ = sync(app_client, officer_h, 12700)
    with_fb, _ = sync(app_client, officer_h, 12700, fb())
    assert plain["result"] == with_fb["result"] == "created"
    a = db.table("meter_readings").select("*").eq("id", plain["reading_id"]).execute().data[0]
    b = db.table("meter_readings").select("*").eq("id", with_fb["reading_id"]).execute().data[0]
    for col in ("reading_value", "previous_reading", "units_consumed", "reading_status", "original_reading_value"):
        assert a[col] == b[col], col
    assert rows(db, plain["reading_id"]) == []
    (row,) = rows(db, with_fb["reading_id"])
    assert row["outcome"] == "accepted" and row["suggested_reading"] == "12700" and row["model_version"] == MODEL
    assert float(row["detector_confidence"]) == 0.7322 and row["display_type"] == "lit_lcd"


def test_meter_readings_has_no_ai_columns_and_feedback_has_no_personal_or_image_data(db):
    cols = {r["column_name"] for r in db.run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'meter_readings'")}
    assert not any(c.startswith("ai_") or "suggest" in c for c in cols)
    fb_cols = {r["column_name"] for r in db.run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'reading_ai_feedback'")}
    assert fb_cols == {"id", "reading_id", "outcome", "decision", "suggested_reading", "display_type", "reasons",
                       "detector_confidence", "reader_confidence", "variant_agreement", "model_version", "created_at"}


def test_no_workflow_function_reads_the_feedback_table(db):
    defs = db.run("SELECT proname, prosrc FROM pg_proc WHERE proname LIKE %s AND proname <> 'mv_record_ai_feedback'",
                  ("mv\\_%",))
    assert defs and not any("reading_ai_feedback" in d["prosrc"] for d in defs)


def test_approval_units_and_baseline_ignore_the_suggestion(app_client, db, officer_h, admin_h):
    # officer typed 12700, the model had suggested 12760 (edited)
    res, _ = sync(app_client, officer_h, 12700, fb("edited", "12760"))
    r = app_client.post(f"/readings/{res['reading_id']}/approve", json={"remarks": "ok"}, headers=admin_h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reading_value"] == 12700.0 and body["units_consumed"] == 80.0
    base = db.table("consumers").select("previous_reading").eq("id", CONSUMER).execute().data[0]["previous_reading"]
    assert float(base) == 12700.0


def test_reviewer_correction_keeps_officer_value_for_evaluation(app_client, officer_h, admin_h):
    res, _ = sync(app_client, officer_h, 12700, fb("accepted", "12700"))
    r = app_client.post(f"/readings/{res['reading_id']}/approve", json={"corrected_reading": 12705}, headers=admin_h)
    assert r.status_code == 200, r.text
    d = app_client.get(f"/readings/{res['reading_id']}/details", headers=admin_h).json()
    assert d["reading"]["reading_value"] == 12705.0
    # compared with what the OFFICER submitted (original_reading_value), not the correction
    assert d["ai_feedback"]["matches_officer_reading"] is True


# ---------------------------------------------------------------- compatibility & robustness
def test_older_client_without_feedback_still_syncs(app_client, db, officer_h):
    res, _ = sync(app_client, officer_h, 12700)
    assert res["result"] == "created" and rows(db, res["reading_id"]) == []


@pytest.mark.parametrize("bad", [
    {"outcome": "bogus"},
    {"outcome": "accepted"},                                             # no suggestion
    {"outcome": "unavailable", "suggested_reading": "12700"},            # digits without a suggestion
    {"outcome": "not_offered", "decision": "auto_suggest"},
    fb(suggested="12a00"),
    fb(reasons=["<script>"]),
    fb(model_version="x" * 200),
    fb(detector_confidence=1.7),
    "not-an-object",
])
def test_invalid_feedback_is_dropped_and_reading_is_still_created(app_client, db, officer_h, bad):
    res, _ = sync(app_client, officer_h, 12700, bad)
    assert res["result"] == "created"
    assert rows(db, res["reading_id"]) == []


def test_feedback_failure_never_blocks_submission(app_client, db, officer_h, monkeypatch):
    """e.g. backend deployed before migration 017: the RPC fails, the reading is still created."""
    from tests.fakes import pg_client

    real = pg_client.PgClient.rpc

    def broken(self, function, params):
        if function == "mv_record_ai_feedback":
            raise RuntimeError("function mv_record_ai_feedback does not exist")
        return real(self, function, params)
    monkeypatch.setattr(pg_client.PgClient, "rpc", broken)
    res, _ = sync(app_client, officer_h, 12700, fb())
    assert res["result"] == "created"
    assert db.table("meter_readings").select("id").eq("id", res["reading_id"]).execute().data


def test_offline_retry_first_write_wins(app_client, db, officer_h):
    cid, captured = str(uuid.uuid4()), now_iso()
    first, _ = sync(app_client, officer_h, 12700, fb("accepted"), client_id=cid, captured=captured)
    again, _ = sync(app_client, officer_h, 12700, fb("rejected"), client_id=cid, captured=captured)
    assert first["result"] == "created" and again["result"] == "duplicate"
    assert first["reading_id"] == again["reading_id"]
    (row,) = rows(db, first["reading_id"])
    assert row["outcome"] == "accepted"


def test_retry_can_attach_feedback_that_was_missing(app_client, db, officer_h):
    cid, captured = str(uuid.uuid4()), now_iso()
    first, _ = sync(app_client, officer_h, 12700, None, client_id=cid, captured=captured)
    again, _ = sync(app_client, officer_h, 12700, fb(), client_id=cid, captured=captured)
    assert again["result"] == "duplicate" and len(rows(db, first["reading_id"])) == 1


def test_conflicting_retry_records_nothing(app_client, db, officer_h):
    cid = str(uuid.uuid4())
    first, _ = sync(app_client, officer_h, 12700, None, client_id=cid)
    r = app_client.post("/sync/", json={"reading": {"client_reading_id": cid, "consumer_id": CONSUMER,
                        "reading_value": 12999, "captured_at": now_iso(), "ai_feedback": fb()}}, headers=officer_h)
    assert r.status_code == 409
    assert rows(db, first["reading_id"]) == []


def test_bulk_sync_mixed_old_and_new_clients(app_client, db, officer_h):
    items = [{"client_reading_id": str(uuid.uuid4()), "consumer_id": CONSUMER, "reading_value": 12700,
              "captured_at": now_iso(), **({"ai_feedback": fb()} if i == 0 else {})} for i in range(2)]
    r = app_client.post("/sync/bulk", json={"readings": items}, headers=officer_h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert [o["result"] for o in out] == ["created", "created"]
    assert len(rows(db, out[0]["reading_id"])) == 1 and rows(db, out[1]["reading_id"]) == []


# ---------------------------------------------------------------- outcomes
def test_accepted_but_different_is_stored_as_edited(app_client, db, officer_h):
    res, _ = sync(app_client, officer_h, 12700, fb("accepted", "12760"))
    assert rows(db, res["reading_id"])[0]["outcome"] == "edited"


def test_edited_back_to_the_suggestion_is_stored_as_accepted(app_client, db, officer_h):
    res, _ = sync(app_client, officer_h, 12700, fb("edited", "012700"))
    (row,) = rows(db, res["reading_id"])
    assert row["outcome"] == "accepted" and row["suggested_reading"] == "12700"   # leading zeros stripped


def test_rejected_needs_confirmation_is_kept(app_client, db, officer_h):
    res, _ = sync(app_client, officer_h, 12700, fb("rejected", "12100", "needs_confirmation", reasons=["display_type_unlit_lcd"]))
    (row,) = rows(db, res["reading_id"])
    assert row["outcome"] == "rejected" and row["decision"] == "needs_confirmation" and row["reasons"] == ["display_type_unlit_lcd"]


def test_not_offered_and_unavailable(app_client, db, officer_h):
    drum, _ = sync(app_client, officer_h, 12700, {"outcome": "not_offered", "decision": "manual", "display_type": "drum",
                                                  "reasons": ["drum_counter_not_supported"], "model_version": MODEL})
    offline, _ = sync(app_client, officer_h, 12700, {"outcome": "unavailable"})
    assert rows(db, drum["reading_id"])[0]["suggested_reading"] is None
    (u,) = rows(db, offline["reading_id"])
    assert u["outcome"] == "unavailable" and u["decision"] is None and u["model_version"] is None


def test_readings_create_endpoint_accepts_feedback_too(app_client, db, officer_h):
    r = app_client.post("/readings/create", json={"consumer_id": CONSUMER, "reading_value": 12700,
                        "captured_at": now_iso(), "ai_feedback": fb()}, headers=officer_h)
    assert r.status_code == 201, r.text
    assert "ai_feedback" not in r.json()
    assert len(rows(db, r.json()["id"])) == 1


# ---------------------------------------------------------------- access & exposure
def test_function_skips_a_reading_of_another_officer(app_client, db, officer_h):
    res, _ = sync(app_client, officer_h, 12700)
    out = db.rpc("mv_record_ai_feedback", {
        "p_reading_id": res["reading_id"], "p_officer_id": ADMIN_ID, "p_outcome": "unavailable", "p_decision": None,
        "p_suggested_reading": None, "p_model_version": None, "p_display_type": None, "p_reasons": None,
        "p_detector_confidence": None, "p_reader_confidence": None, "p_variant_agreement": None}).execute().data
    assert out["result"] == "skipped" and rows(db, res["reading_id"]) == []
    ok = db.rpc("mv_record_ai_feedback", {
        "p_reading_id": res["reading_id"], "p_officer_id": OFFICER_ID, "p_outcome": "unavailable", "p_decision": None,
        "p_suggested_reading": None, "p_model_version": None, "p_display_type": None, "p_reasons": None,
        "p_detector_confidence": None, "p_reader_confidence": None, "p_variant_agreement": None}).execute().data
    assert ok["result"] == "recorded"


def test_db_constraints_backstop_inconsistent_rows(app_client, db, officer_h):
    from postgrest.exceptions import APIError

    res, _ = sync(app_client, officer_h, 12700)
    with pytest.raises(APIError):
        db.run("INSERT INTO reading_ai_feedback (reading_id, outcome, decision) VALUES (%s, 'accepted', 'auto_suggest')",
               (res["reading_id"],))
    with pytest.raises(APIError):
        db.run("INSERT INTO reading_ai_feedback (reading_id, outcome, suggested_reading) VALUES (%s, 'unavailable', '1')",
               (res["reading_id"],))


def test_details_expose_feedback_list_does_not(app_client, officer_h, admin_h, lcr_h):
    res, _ = sync(app_client, officer_h, 12700, fb("edited", "12760"))
    plain, _ = sync(app_client, officer_h, 12700)
    for h in (officer_h, admin_h, lcr_h):
        d = app_client.get(f"/readings/{res['reading_id']}/details", headers=h)
        assert d.status_code == 200, d.text
        f = d.json()["ai_feedback"]
        assert f["outcome"] == "edited" and f["suggested_reading"] == "12760" and f["matches_officer_reading"] is False
        assert d.json()["reading"]["reading_value"] == 12700.0
    assert app_client.get(f"/readings/{plain['reading_id']}/details", headers=admin_h).json()["ai_feedback"] is None
    listed = app_client.get("/readings/", headers=admin_h).json()
    items = listed["items"] if isinstance(listed, dict) else listed
    assert items and all("ai_feedback" not in i for i in items)


def test_documented_evaluation_query_runs_and_counts_correctly(app_client, db, officer_h):
    """The query in docs/AI_FEEDBACK.md is executed as written."""
    import re
    from pathlib import Path

    doc = (Path(__file__).resolve().parents[2] / "docs" / "AI_FEEDBACK.md").read_text()
    query = re.search(r"```sql\n(SELECT f\.model_version.*?;)\n```", doc, re.S).group(1)
    sync(app_client, officer_h, 12700, fb("accepted", "12700"))
    sync(app_client, officer_h, 12700, fb("edited", "12760"))
    out = {(r["outcome"]): (r["n"], r["suggestion_equals_officer_value"]) for r in db.run(query)
           if r["model_version"] == MODEL}
    assert out["accepted"] == (1, 1) and out["edited"] == (1, 0)
