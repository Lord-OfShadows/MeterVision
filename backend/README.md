# MeterVision backend

The FastAPI service behind the officer app and the dashboard. It owns authentication and role checks, stores readings and photos in Supabase, reads meters from photos, flags anomalies and runs the review workflow.

## Highlights

- **One REST API for both clients.** 14 routers: auth, users, consumers, assignments, readings, images, sync, OCR, anomalies, LCR, notifications, dashboard, audit logs, and the ML read-meter endpoint.
- **Role checks on every endpoint**, with the role loaded from the database on each request ([docs/SECURITY.md](docs/SECURITY.md)).
- **Idempotent offline sync** on `client_reading_id`, decided atomically in the database.
- **Workflow in SQL functions.** Ingest, approve, reject and LCR decisions each run in one transaction and write an audit row.
- **Meter-reading model** (ONNX detector + CRNN digit reader + photo classifier) behind `POST /api/v1/ml/read-meter` and the post-submit photo check, with the old EasyOCR pipeline as a fallback.
- **Observable.** JSON logs with one `request_id` per request (returned as `X-Request-ID`), secrets redacted, no consumer PII in logs. `/health` reports which models loaded.

## How a request flows

```mermaid
flowchart LR
    REQ["HTTP request"] --> MW["Middleware<br/>request id · upload size check"]
    MW --> CORS["CORS"]
    CORS --> R["Router<br/>require_role(...)"]
    R --> AUTH["get_current_user<br/>JWT + users row"]
    R --> S["Service"]
    S --> ACC["AccessService<br/>officer scoping"]
    S --> DB[("Supabase<br/>tables + mv_* RPC")]
    S --> ST[("Storage")]
    S --> ML["ML pipeline"]
    S --> AUD["AuditService"]
    S --> NOT["NotificationService"]
```

| Folder | Contents |
|---|---|
| `app/main.py` | App, middleware, exception handlers, router list, `/health` |
| `app/core/` | Settings, JWT and password hashing, logging, pagination, error envelope |
| `app/routers/` | One router per resource; HTTP shape and role checks only |
| `app/services/` | Business logic: reading, sync, image, OCR, review, anomaly, LCR, notification, audit, AI feedback |
| `app/ml/meter_reader/` | Current pipeline: `detector.py`, `reader.py`, `classifier.py`, `quality.py`, `policy.py`, `pipeline.py` |
| `app/ml/` | Legacy pipeline: EasyOCR helpers, digit model, fusion, reading parser |
| `app/models/` | Pydantic request/response models and enums |
| `database/migrations/` | `001`–`017`, applied in order |
| `models/` | `meter_reader/` (current), `meter_reader_r2/` (rollback), `digit_reader.pt` (legacy) |
| `scripts/` | Batch evaluation and detector parity check |
| `tests/` | `unit/`, `api/`, `sql/`, `fakes/`, `fixtures/` |

## Requirements

- Python **3.10–3.12** (3.11 recommended; numpy 1.26 has no official 3.13 wheels)
- A Supabase project: the database plus a Storage bucket (default `meter-images`)
- About 2 GB of RAM per worker (EasyOCR + PyTorch + ONNX models)

## Setup

```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
# CPU-only PyTorch (the default PyPI wheels bundle CUDA, several GB):
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
```

Create `backend/.env`. Only three variables are required:

```env
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SERVICE_KEY=<service-role key>
JWT_SECRET=<at least 32 random characters>
```

Every other setting has a default. The full list is in [docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md#backend-configuration).

> **Warning:** `uvicorn` reads `.env` from the current folder. Point development at a separate Supabase project, never at production.

EasyOCR downloads its weights (~100 MB) into `~/.EasyOCR` the first time it runs. With `PRELOAD_MODELS=true` that happens at startup; a failure is logged and shown by `/health`, and startup continues.

## Database migrations

Apply every file in `database/migrations/` **in order** (Supabase SQL editor or `psql`). Each file is one transaction and can be re-run.

```bash
for f in database/migrations/*.sql; do psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"; done
```

| File | What it does | Destructive? |
|---|---|---|
| `001`–`011` | Original schema | no |
| `012_auth_hardening.sql` | `users.token_version`, `password_reset_tokens` | no |
| `013_protect_history.sql` | Consumer archiving, history foreign keys → `RESTRICT`, fixes `officer_id NOT NULL + SET NULL`, review columns, consumer baseline pointer (+ backfill of the new columns only) | no rows deleted |
| `014_validation_sync_audit.sql` | `client_reading_id`, OCR validation columns, image hash/crop columns, de-dup unique indexes | **stops** with a message if duplicates exist; never deletes |
| `015_workflow_functions.sql` | Transactional functions (ingest, approve, reject, LCR decision, audit); `EXECUTE` revoked from `anon` / `authenticated` | no |
| `016_enable_rls.sql` | RLS on every table (the backend's service-role key bypasses it) | no |
| `017_reading_ai_feedback.sql` | `reading_ai_feedback` table + `mv_record_ai_feedback` ([docs/AI_FEEDBACK.md](docs/AI_FEEDBACK.md)) | no |

For an existing database:

1. Take a backup (Supabase → Database → Backups, or `pg_dump`).
2. Run the migrations you haven't applied yet, in order.
3. If 014 stops, run the query it prints, merge or remove the duplicates yourself, and re-run 014.
4. Deploy the new backend, then the dashboard and the app.

After 016, nothing can read the tables with the **anon** key. If you ever add direct client access to Supabase, write RLS policies first.

`seed_data.sql` (development only) can be applied after the migrations. Seed logins: `seed.admin@pspcl.com / Admin@123`, `officer@pspcl.com / Officer@123`, `lcr@pspcl.com / Lcr@123`. Never load it into production.

## Run

```bash
uvicorn app.main:app --reload --port 8000
curl localhost:8000/health          # about 15 s while the models load
```

Interactive API docs: <http://localhost:8000/docs>.

Docker:

```bash
docker build -t metervision-backend backend/
docker run --env-file backend/.env -p 8000:8000 metervision-backend
```

## API overview

| Prefix | Used by | Purpose |
|---|---|---|
| `/auth` | all | login, refresh, logout, me, profile, password change and reset, register (admin) |
| `/users` | admin (`/users/officers`: admin, LCR) | user management |
| `/consumers` | all (officers: assigned only) | list, search, create, update, archive |
| `/assignments` | admin | assign consumers to officers |
| `/readings` | all (officers: own) | create, list, details, update, approve, reject, units, anomaly |
| `/sync` | officer, admin | offline ingest (`/`, `/bulk`), pending items, admin retry / mark |
| `/images` | officer (own), admin, LCR | upload, list, get, delete |
| `/ocr` | officer (own), admin, LCR | post-submit photo check, result, reviewer verify |
| `/api/v1/ml/read-meter` | officer, admin | AI reading suggestion (stores nothing) |
| `/anomalies` | admin, LCR | create, list, get, update |
| `/lcr` | admin, LCR | cases: create (admin), list, approve, reject, revisit |
| `/notifications` | all | own notifications, unread count, mark read |
| `/dashboard` | admin, LCR | summary counts and daily trends |
| `/audit-logs` | admin | audit trail |
| `/health` | anyone | status and model state |

The per-endpoint role matrix is in [docs/SECURITY.md](docs/SECURITY.md#authorization-matrix). Accounts are created by admins (`POST /users/` or `POST /auth/register` with an admin token). Officers only see the consumers assigned to them: assign with `POST /assignments/ {"officer_id": ..., "consumer_ids": [...]}`.

## ML

```mermaid
flowchart LR
    IMG["Photo"] --> V["Validate + EXIF rotate<br/>resize to 1280 px"]
    V --> Q["Quality<br/>sharpness · brightness · glare"]
    V --> CL["Classifier<br/>meter type · readable"]
    V --> D["Detector<br/>reading region"]
    D --> C["7 crop variants"]
    C --> RD["Digit reader<br/>majority vote"]
    RD --> W["Wider-crop check"]
    Q --> P{"Policy"}
    W --> P
    CL --> PC["photo_check<br/>retake advice"]
    P --> OUT["auto_suggest ·<br/>needs_confirmation ·<br/>manual"]
```

| Document | Covers |
|---|---|
| [docs/ML_METER_READER.md](docs/ML_METER_READER.md) | Current models, pipeline, decision policy, measured results, rollback |
| [docs/MOBILE_READ_METER_API.md](docs/MOBILE_READ_METER_API.md) | Request/response contract and recommended officer UX |
| [docs/AI_FEEDBACK.md](docs/AI_FEEDBACK.md) | Recording what the officer did with a suggestion |
| [docs/ML_PIPELINE.md](docs/ML_PIPELINE.md) | Legacy EasyOCR + digit-model pipeline (fallback) |

## Tests

```bash
pip install -r requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
pytest tests/unit                       # no external services

# API + SQL tests need a THROWAWAY PostgreSQL 14+ server (never production).
# They create database `metervision_pytest`, apply all migrations + seed,
# and roll back every test.
docker run -d --name mv-test-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:16
MV_TEST_PG_DSN="host=127.0.0.1 port=5432 user=postgres password=postgres" pytest
```

| Folder | What it tests |
|---|---|
| `tests/unit/` | Reading parser and fusion, image pipeline, meter-reader pipeline and API on real anonymised photos (`fixtures/meter_images/`), photo-check adapter, current models, evaluation script |
| `tests/api/` | Role matrix and scoping, submit → sync → photo check → review → approve, idempotent sync, AI feedback, SQL workflow functions |
| `tests/sql/` | Plain-SQL checks for the workflow functions |

The API tests replace the Supabase client with `tests/fakes/pg_client.py`, which runs the same PostgREST-style builder calls as SQL. It covers the real schema, constraints and RPC functions, but not PostgREST itself: smoke-test against your Supabase project after deploying (especially the `consumers!inner(...)` embedded filters and RPC calls).

## Logging

JSON lines on stdout (`app/core/logging.py`), one `request_id` per request (also returned as `X-Request-ID`). Passwords, tokens and secrets are redacted; consumer PII is not logged (IDs only). 5xx responses are logged as errors and 401/403 as `http.auth_denied`.
