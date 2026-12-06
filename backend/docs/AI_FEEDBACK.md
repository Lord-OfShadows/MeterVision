# AI-suggestion feedback (migration 017)

Records what the meter-reading model suggested in the field and what the officer did with it,
so real-world model performance can be measured. **It never changes a reading.**

> **Status:** the backend, the migration and the dashboard's reading detail support this. The Flutter app does not send `ai_feedback` yet.

```mermaid
sequenceDiagram
    participant A as App
    participant S as POST /sync/
    participant I as mv_ingest_reading
    participant F as mv_record_ai_feedback
    participant D as Dashboard

    A->>S: reading + optional ai_feedback
    S->>I: store the reading (unchanged path)
    I-->>S: created / duplicate
    alt ai_feedback valid and caller owns the reading
        S->>F: insert (first write wins)
    else invalid, conflict, or table missing
        S->>S: log and drop it
    end
    S-->>A: 200, reading accepted either way
    D->>S: GET /readings/{id}/details
    Note over D: shows ai_feedback + matches_officer_reading
```

## Authority
- `meter_readings.reading_value` remains the authoritative reading. After a reviewer correction,
  `original_reading_value` keeps the officer's value.
- Feedback lives in its own table, `reading_ai_feedback`.
  - No `mv_*` workflow function reads it, and no column was added to `meter_readings`.
  - So units, anomalies, LCR, approval / rejection, baselines, the reading list and the dashboard figures are unaffected (covered by tests).
- `mv_ingest_reading` is **unchanged**.
  - It is referenced by exact signature in 015 (REVOKE/GRANT), in `workflow_service.py` and in `tests/sql`.
  - Changing it would need DROP + recreate + re-grant, which would put the submission path at risk for metadata that doesn't need to be in the same transaction.
  - Feedback is written by `mv_record_ai_feedback(...)` right after ingestion.

## Wire contract (optional field, app → backend)
`POST /sync/`, `POST /sync/bulk` (each `OfflineReading`) and `POST /readings/create` accept an optional `ai_feedback` object:

```json
"ai_feedback": {
  "outcome": "accepted",                 // accepted | edited | rejected | not_offered | unavailable
  "decision": "auto_suggest",            // auto_suggest | needs_confirmation | manual   (null when unavailable)
  "suggested_reading": "20252",          // digits; required for accepted/edited/rejected, absent otherwise
  "display_type": "lit_lcd",             // lit_lcd | unlit_lcd | drum | unknown
  "reasons": [],                         // reason codes from the ML response, <= 20
  "detector_confidence": 0.7322,         // from result.confidence (uncalibrated, 0-1)
  "reader_confidence": 0.9998,
  "variant_agreement": 1.0,
  "model_version": "metervision-reader-2026.11-det_r2-reader_r2"
}
```

| outcome | when |
|---|---|
| `accepted` | the officer kept the suggested digits unchanged |
| `edited` | the officer started from the suggestion and changed it |
| `rejected` | the officer dismissed the suggestion and typed the reading |
| `not_offered` | the model returned `decision: manual` (no suggestion; e.g. drum counter) |
| `unavailable` | no AI result: offline, timeout, HTTP error, model down |

Rules applied by the backend:
- **Optional:** older app builds send nothing, so no row is stored.
- **Never blocking:** an invalid `ai_feedback` is **dropped** and the reading is still accepted (never a 422). The table being missing, or an RPC error, is also logged and ignored.
- **One row per reading, first write wins.** An offline retry that replays the payload is ignored. A retry may attach feedback that was missing the first time.
- **Ownership:** only the officer who submitted the reading can attach feedback. A `conflict` (same `client_reading_id`, different reading) records nothing.
- **Sanity:**
  - `accepted` with digits different from the submitted value is stored as `edited`.
  - `edited` back to exactly the suggestion is stored as `accepted`.
  - Leading zeros are stripped.
- **What's stored:**
  - Stored: reading id, outcome, decision, suggested digits, display type, reason codes, three uncalibrated scores, model version, timestamp.
  - Not stored: photos, names, account or meter numbers, GPS, device data.

## Read side
`GET /readings/{id}/details` returns `ai_feedback` (or `null`). It includes `matches_officer_reading`: the suggestion compared with the officer's **submitted** value.
`GET /readings/` and the reading responses do not include it.

## Migration
`database/migrations/017_reading_ai_feedback.sql`:
- table `reading_ai_feedback` (UNIQUE `reading_id`, FK `ON DELETE CASCADE`, CHECK constraints mirroring the API rules), 2 indexes;
- RLS enabled, with `anon` / `authenticated` privileges revoked;
- `mv_record_ai_feedback(...)`, executable by `service_role` only.

Re-runnable. Rollback:
```sql
DROP FUNCTION IF EXISTS mv_record_ai_feedback(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT[], NUMERIC, NUMERIC, NUMERIC);
DROP TABLE IF EXISTS reading_ai_feedback;
```
Deploy order does not matter: backend code without the migration simply logs `ai_feedback.record_failed` and keeps working.

## Evaluation query (run with the service role; deliberately not a view)
```sql
SELECT f.model_version, f.decision, f.outcome, count(*) AS n,
       count(*) FILTER (WHERE f.suggested_reading = CASE WHEN o.v = trunc(o.v) THEN trunc(o.v)::bigint::text
                                                       ELSE rtrim(o.v::text, '0') END
       ) AS suggestion_equals_officer_value
FROM reading_ai_feedback f
JOIN meter_readings r ON r.id = f.reading_id
CROSS JOIN LATERAL (SELECT COALESCE(r.original_reading_value, r.reading_value) AS v) o
GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
```
A plain view in `public` would bypass RLS through Supabase's auto-generated API, which is why this ships as a query.
