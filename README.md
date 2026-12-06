# MeterVision

An AI-assisted electricity meter reading system for PSPCL (Punjab State Power Corporation Limited). Field officers capture meter photos and readings in a Flutter app that works offline. A FastAPI backend reads each photo with a vision model and sends suspicious readings to a human review (LCR) queue. Admins and reviewers work from a React dashboard.

## Highlights

- **Offline first.** The officer app keeps readings in a local Hive queue and syncs them when the network returns, with exponential backoff (1, 2, 4, 8, 16 minutes, capped at 30) and a dead-letter list so a capture is never silently lost.
- **Idempotent sync.** Every reading carries a `client_reading_id` generated at capture time. A retry returns `duplicate`; reusing the id for different data returns `conflict` and never overwrites the server copy.
- **AI suggests, the officer decides.** `POST /api/v1/ml/read-meter` reads the meter from the photo (ONNX detector + CRNN digit reader + photo classifier) and returns `auto_suggest`, `needs_confirmation` or `manual`. The app never submits a predicted value on its own.
- **Retake advice, not a block.** A photo classifier flags glare, blur, darkness or "no meter" and suggests a retake. After 3 retakes the app stops asking.
- **Second check after submit.** Once the photo is uploaded, the server reads it again and compares it with the officer's value (`match`, `mismatch`, `inconclusive`, `unsupported`). Only a confident read can mark a reading as a mismatch.
- **Anomalies route to review.** Negative consumption, consumption above 3× the recent average, a reading mismatch, a meter-number mismatch or a poor photo move the reading to `review` and open an LCR case.
- **Humans approve.** No reading is approved by the AI. Approval (with an optional correction), rejection and LCR decisions are database functions that run in one transaction and write an audit log entry.
- **Role-based access.** Three roles (`admin`, `lcr`, `officer`), checked on the server for every endpoint. Officers only see the consumers assigned to them.
- **Feedback for the model.** The backend can record whether the officer accepted, edited or rejected each AI suggestion (`ai_feedback`), so real-world accuracy can be measured without touching the reading itself. The app doesn't send it yet.

## Architecture

```mermaid
flowchart LR
    subgraph FIELD["Field"]
        APP["Flutter officer app<br/>Riverpod · Hive queue · camera"]
    end

    subgraph OFFICE["Office"]
        DASH["React dashboard<br/>admin + LCR reviewers"]
    end

    subgraph API["FastAPI backend"]
        ROUTERS["Routers<br/>auth · consumers · readings · sync<br/>images · ocr · anomalies · lcr · ml"]
        SERVICES["Services<br/>validation · anomaly · review · audit"]
        ML["Meter-reading model<br/>ONNX detector + reader + classifier"]
        LEGACY["Legacy OCR<br/>EasyOCR + digit model (fallback)"]
    end

    subgraph SUPA["Supabase"]
        PG[("PostgreSQL<br/>tables + mv_* workflow functions")]
        STORE[("Storage<br/>meter-images bucket")]
    end

    APP -->|"JWT · REST"| ROUTERS
    DASH -->|"JWT · REST"| ROUTERS
    ROUTERS --> SERVICES
    ROUTERS -->|"read-meter"| ML
    SERVICES -->|"photo check"| ML
    SERVICES -.->|"if the model can't load"| LEGACY
    SERVICES -->|"service-role key"| PG
    SERVICES --> STORE
```

The backend is the only component that talks to Supabase. It uses the service-role key, and row-level security is switched on for every table with no policies, so the public anon key can't read or write anything. The app and the dashboard only ever call the REST API with a bearer token.

The workflow steps that must not half-happen (ingest a reading, approve, reject, decide an LCR case) live in PostgreSQL functions (`mv_ingest_reading`, `mv_approve_reading`, `mv_reject_reading`, `mv_lcr_decide`). Each runs in one transaction and writes its own audit row.

## How it works

### 1. Capture and AI suggestion

The officer picks an assigned consumer, takes a photo, and the app asks the backend for a suggested reading. The photo is processed in memory and is **not stored** by this call.

```mermaid
sequenceDiagram
    actor O as Officer
    participant A as Flutter app
    participant ML as POST /api/v1/ml/read-meter
    participant H as Hive queue

    O->>A: take photo
    A->>ML: photo (multipart "file"), 15 s timeout
    alt model answers
        ML-->>A: decision + reading + photo_check
        alt photo_check.retake
            A-->>O: orange Retake card (advice only)
        end
        alt auto_suggest
            A-->>O: field pre-filled, officer must confirm
        else needs_confirmation
            A-->>O: suggestion shown, not pre-filled
        else manual
            A-->>O: empty field, numeric keypad
        end
    else offline, timeout or error
        A-->>O: manual entry
    end
    O->>A: confirm or type the reading
    A->>H: save draft (reading, photo path, GPS)
```

| Decision | When | What the app does |
|---|---|---|
| `auto_suggest` | Back-lit LCD, detector ≥ 0.6, reader ≥ 0.8, all 7 crop variants agree, wider crop reads the same, sharp, little glare, 4–6 digits | Pre-fills the field. The officer still has to confirm |
| `needs_confirmation` | A reading was found but at least one check failed | Shows it in an amber box. The officer taps it or types |
| `manual` | No display, drum counter, severe blur, invalid image, model error | No reading. The officer types it |

Details: [backend/docs/ML_METER_READER.md](backend/docs/ML_METER_READER.md) and [backend/docs/MOBILE_READ_METER_API.md](backend/docs/MOBILE_READ_METER_API.md).

### 2. Offline sync

The local queue is the source of truth for unsent work. When the device is online the app drains it, one draft at a time, in three steps:

```mermaid
sequenceDiagram
    participant A as Flutter app
    participant S as POST /sync/
    participant I as POST /images/upload
    participant C as POST /ocr/process/{image_id}
    participant DB as PostgreSQL

    A->>S: reading + client_reading_id
    S->>DB: mv_ingest_reading
    DB-->>S: created / duplicate / conflict
    S-->>A: reading_id, sync row = pending
    A->>I: photo + reading_id
    I-->>A: image_id (photo saved to Storage)
    A->>C: run the photo check
    C->>DB: store OCR result, compare with officer value
    C->>DB: anomalies → reading to review + LCR case
    C-->>A: validation_status, sync row = success
```

- A network failure stops the whole pass at once, so the queue doesn't use up every draft's retry budget against a dead connection.
- A draft is tried at most 5 times (matching `MAX_SYNC_RETRIES` on the server). After that it is dead-lettered: it stays on the device and is shown on the sync screen for manual action.
- `POST /sync/bulk` takes up to 50 readings and handles each one separately. It is deliberately not one transaction: earlier items stay stored if a later one fails.

### 3. Validation and anomalies

Two checks can flag a reading.

**On submit** (`mv_ingest_reading` and `AnomalyService`), against the consumer's approved history:

| Anomaly | Severity | Rule |
|---|---|---|
| `negative_consumption` | high | reading lower than the previous approved reading |
| `high_consumption` | medium | units > 3× the average of the last 6 approved readings (needs at least 3) |

**After the photo check** (`OCRService`), against the photo:

| Anomaly | Severity | Rule |
|---|---|---|
| `reading_mismatch` | high | a confident model read differs from the officer's value by more than 1 kWh |
| `meter_number_mismatch` | medium | the serial read from the photo confidently differs from the consumer's meter number |
| `image_quality` | low | the photo was classified as blur, reflection or irrelevant |

An uncertain read is `inconclusive` and never counts against the officer. If the model can read the officer's own number in the photo (`verify`), an inconclusive check becomes a `match`.

Any finding moves the reading from `pending` to `review`, opens an LCR case (or reuses the open one), and notifies every LCR reviewer. A high-severity finding also notifies the admins.

### 4. Review and approval

```mermaid
stateDiagram-v2
    [*] --> pending: officer submits
    pending --> review: anomaly found
    pending --> completed: admin / LCR approves
    pending --> rejected: admin / LCR rejects
    review --> completed: approve (optionally with a corrected value)
    review --> rejected: reject
    review --> review: LCR requests a revisit
    completed --> [*]
    rejected --> [*]
```

- **Approve** recomputes consumption against the latest approved reading captured before this one, resolves the open anomalies, closes the LCR case and moves the consumer's baseline forward. It refuses a reading lower than the previous approved one: the schema has no meter-replacement model, so those need an explicit correction.
- A correction keeps the officer's value in `original_reading_value`; `reading_value` becomes the corrected one.
- Approving or rejecting twice with the same input is a no-op. A conflicting second decision is refused.
- An LCR reviewer can only decide cases that are unassigned or assigned to them.

### 5. Roles

```mermaid
flowchart TB
    subgraph officer["Field officer · mobile app only"]
        O1["see assigned consumers"]
        O2["capture + submit readings"]
        O3["upload photos, run the photo check"]
        O4["see own readings and sync items"]
    end
    subgraph lcr["LCR reviewer · dashboard"]
        L1["see all readings, images, anomalies"]
        L2["approve / reject / correct readings"]
        L3["decide LCR cases: approve, reject, revisit"]
    end
    subgraph admin["Admin · dashboard"]
        A1["everything LCR can do"]
        A2["manage users, consumers, assignments"]
        A3["sync queue actions, audit logs"]
    end
```

Officers can't sign in to the dashboard. The full endpoint-by-role matrix is in [backend/docs/SECURITY.md](backend/docs/SECURITY.md).

## Quick start

Requires Python 3.11 (3.10–3.12 work), Node 18+, Flutter with Dart 3.10.7+, and a Supabase project. The backend tests only need a plain PostgreSQL 14+.

```bash
# 1. Backend
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
# create backend/.env (see docs/DEPLOYMENT.md for every variable)
uvicorn app.main:app --reload --port 8000
curl localhost:8000/health                              # wait ~15 s for the models to load

# 2. Dashboard (new terminal)
cd dashboard
echo "VITE_API_BASE_URL=http://127.0.0.1:8000" > .env
npm ci && npm run dev                                   # http://localhost:5173

# 3. Officer app (new terminal, emulator or device connected)
cd app
flutter pub get
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000   # Android emulator → host
```

Minimum `backend/.env`:

```env
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SERVICE_KEY=<service-role key>
JWT_SECRET=<at least 32 random characters>
```

> **Warning:** `uvicorn` reads `backend/.env`. If that file points at the production Supabase project, everything you do locally happens in production. Use a separate Supabase project for development.

Apply the database migrations before the first run: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#database). The development seed (`backend/database/seed_data.sql`) creates three logins: `seed.admin@pspcl.com / Admin@123`, `officer@pspcl.com / Officer@123` and `lcr@pspcl.com / Lcr@123`. Never load it into production.

## Design decisions

| Decision | Why | Trade-off |
|---|---|---|
| Offline queue on the device, keyed by `client_reading_id` | Officers work in basements and villages with no signal. A stable id makes every retry safe. | The device holds unsent readings; a reinstall before sync loses them. |
| Sync in three calls (reading → photo → photo check) | Each step can be retried on its own, and the reading is saved even if the photo upload or the check fails. | A reading can exist on the server for a while without its photo; the sync row stays `pending` until the check finishes. |
| AI suggestion is a separate call that stores nothing | The suggestion is advice. It can fail, time out or be switched off without touching the reading path. | The photo is uploaded twice: once for the suggestion, once to be stored. |
| `requires_confirmation` is always `true` | The model sometimes reads confidently and wrongly (all 7 crops agree, reader ≥ 0.96, still wrong). | The officer always has to look at the digits. |
| Only `auto_suggest` reads can mark a mismatch | A failed or uncertain read must never count against the officer. | Some wrong readings are only caught by consumption rules or by a reviewer. |
| Workflow steps as PostgreSQL functions | Ingest, approve, reject and LCR decisions each touch several tables; one transaction means no half-approved reading. | Business logic is split between Python and SQL; changing a function means a new migration. |
| Service-role key on the server, RLS on with no policies | Clients can never reach the database directly, even if the anon key leaks. | Every read goes through the API; there is no direct Supabase access from the app. |
| Role read from the database on every request | Deactivating a user or changing a role works at once, and old tokens can't keep a role. | One extra database read per request. |
| `token_version` in every JWT | A password change, reset or deactivation revokes every token the user has. | Logout is client-side only; it doesn't revoke tokens. |
| ONNX models with `onnxruntime` | No `ultralytics` (heavy, AGPL-3.0) on the server; ~0.1 s per photo on CPU. | Models have to be exported and parity-checked (208/208 boxes match the `.pt`). |
| Previous model set kept in `models/meter_reader_r2/` | Rollback is one environment variable (`METER_READER_DIR`) and a restart. | Two model sets in the repository. |
| AI feedback in its own table, written after ingest | Measuring the model can never change, block or slow down a reading. An invalid feedback object is dropped, not rejected. | Feedback is best-effort: if the write fails, it's only logged. |

## Testing

```bash
# Backend: unit tests, no external services
cd backend
pip install -r requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
pytest tests/unit

# Backend: full suite. Needs a THROWAWAY PostgreSQL 14+ (never production).
docker run -d --name mv-test-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:16
MV_TEST_PG_DSN="host=127.0.0.1 port=5432 user=postgres password=postgres" pytest

# Dashboard
cd dashboard && npm run lint && npm run build

# Officer app
cd app && flutter analyze && flutter test
```

- **`tests/unit`:** reading parsing and fusion rules, image pipeline, meter-reader pipeline on 5 real (anonymised) test photos with known answers, the `/api/v1/ml/read-meter` endpoint, the photo-check adapter, the current model set, and the evaluation script.
- **`tests/api`:** a parametrised role matrix, officer scoping, the full submit → sync → photo check → review → approve flow, idempotent sync, AI feedback rules, and the SQL workflow functions. They create a `metervision_pytest` database, apply every migration and the seed, and roll back after each test.
- The API tests swap the Supabase client for `tests/fakes/pg_client.py`, which runs the same PostgREST-style calls as SQL. It covers the real schema, constraints and functions, but not PostgREST itself, so smoke-test against Supabase after deploying.

## Model performance

The current model set (`models/meter_reader/`, trained on 7,122 PSPCL photos from 15 billing exports), scored on 208 validation photos against the reading the officer typed. Details: [backend/docs/ML_METER_READER.md](backend/docs/ML_METER_READER.md).

| | Current (det_mv1 + rdr_mv2) | Previous (det_r2 + reader_r2) |
|---|---|---|
| Display found | 97.6 % | 87.5 % |
| `auto_suggest` photos | 46, of which 43 correct | 37, of which 33 correct |
| `verify` accepts the officer's real reading | 129 of 208 | 107 of 208 |
| `verify` accepts a fake reading (real − 50…400) | 0 of 191 | 0 of 173 |

Processing takes about 0.1 s per photo on 2 CPU cores, not counting upload. These photos also guided checkpoint selection and threshold choice, so the numbers are optimistic. None of the confidence scores are calibrated probabilities.

## Known limitations / future work

- **Drum (mechanical) counters can't be read.** They always go to manual entry.
- **Integer readings only.** The model can't read decimals.
- **Faint and blurry displays are unreliable.** They go to `needs_confirmation` or `manual`.
- **No push notifications.** Notifications are stored and shown in the dashboard; FCM delivery is not wired (`FCM_SERVER_KEY` is ignored).
- **Password-reset e-mail was not tested end-to-end.** Without SMTP settings the endpoint answers normally and logs that delivery isn't configured.
- **Dashboard tokens live in `localStorage`.** An XSS bug would leak a 30-day refresh token. Moving to httpOnly cookies is the recommended step before putting the dashboard on the internet ([SECURITY.md](backend/docs/SECURITY.md#dashboard-token-storage-trade-off)).
- **No meter-replacement model.** A reading lower than the last approved one can't be approved without a correction.
- **No create/edit forms for consumers and officers in the dashboard yet.** The API supports them (`/consumers/`, `/users/`).
- **One worker per container.** Each worker loads its own models (about 1 GB of RAM); scale with more containers.
- **No bill calculation.** There are no tariff tables.
- **The app doesn't send `ai_feedback` yet.** The backend, database and dashboard support it ([AI_FEEDBACK.md](backend/docs/AI_FEEDBACK.md)); the app still has to fill it in on submit.

## Layout

```
backend/                 FastAPI service
  app/main.py            app, middleware, router list, /health
  app/routers/           one file per resource (auth, readings, sync, ml, ...)
  app/services/          business logic (reading, sync, ocr, review, anomaly, lcr, ...)
  app/ml/meter_reader/   current pipeline: detector, reader, classifier, policy
  app/ml/                legacy OCR pipeline (EasyOCR + digit model)
  app/models/            Pydantic request/response models and enums
  database/migrations/   001–017, applied in order
  models/meter_reader/   current ONNX models + model_registry.json
  models/meter_reader_r2/ previous models, for rollback
  scripts/               batch evaluation, detector parity check
  tests/                 unit/, api/, sql/, fakes/, fixtures/
  docs/                  security, ML pipeline, mobile API contract, AI feedback
dashboard/               React 18 + TypeScript + Vite + Tailwind
  src/pages/             one file per route
  src/api/               typed API calls per resource
  src/auth/roles.ts      which role can open which page
app/                     Flutter officer app
  lib/screens/           login, consumer list, capture, verify, submit, sync
  lib/services/          API repositories, sync, AI suggestion
  lib/core/              API client, Hive store, secure storage, router, constants
docs/                    architecture and deployment guides
```

## Documentation

| Document | What it covers |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data model, reading lifecycle, notifications |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Environment variables, migrations, Docker, release order, rollback |
| [backend/README.md](backend/README.md) | Running and testing the backend |
| [backend/docs/SECURITY.md](backend/docs/SECURITY.md) | Tokens, role matrix, database exposure |
| [backend/docs/ML_METER_READER.md](backend/docs/ML_METER_READER.md) | Current meter-reading model, thresholds, measured results |
| [backend/docs/MOBILE_READ_METER_API.md](backend/docs/MOBILE_READ_METER_API.md) | `POST /api/v1/ml/read-meter` contract for the app |
| [backend/docs/AI_FEEDBACK.md](backend/docs/AI_FEEDBACK.md) | Recording what officers did with AI suggestions |
| [backend/docs/ML_PIPELINE.md](backend/docs/ML_PIPELINE.md) | Legacy EasyOCR pipeline (fallback) |
| [dashboard/README.md](dashboard/README.md) | Dashboard pages, setup, troubleshooting |
| [app/README.md](app/README.md) | Officer app screens, offline queue, configuration |

## License

Developed for educational and research purposes.
