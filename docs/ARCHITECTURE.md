# Architecture

How MeterVision is put together: the components, the data model, the life of a reading, and who gets notified when. For setup see the [README](../README.md); for configuration and releases see [DEPLOYMENT.md](DEPLOYMENT.md).

## Components

```mermaid
flowchart TB
    subgraph APP["Flutter officer app (app/)"]
        direction TB
        SCR["Screens<br/>login · consumers · capture · verify · submit · sync"]
        PRV["Riverpod providers"]
        REPO["Repositories<br/>auth · consumer · reading · sync · AI suggestion"]
        HIVE[("Hive boxes<br/>pending_readings · consumers_cache · auth_box")]
        SEC[("Secure storage<br/>tokens")]
        SCR --> PRV --> REPO
        REPO --> HIVE
        REPO --> SEC
    end

    subgraph DASH["React dashboard (dashboard/)"]
        direction TB
        PAGES["Pages<br/>overview · readings · images · sync · anomalies<br/>LCR · consumers · officers · audit · notifications"]
        DAPI["src/api/* (axios)"]
        PAGES --> DAPI
    end

    subgraph BE["FastAPI backend (backend/)"]
        direction TB
        MW["Middleware<br/>request id · upload size limit · CORS · error envelope"]
        RT["Routers (app/routers)"]
        SV["Services (app/services)"]
        MR["Meter reader (app/ml/meter_reader)"]
        LG["Legacy OCR (app/ml)"]
        MW --> RT --> SV
        RT --> MR
        SV --> MR
        SV -.-> LG
    end

    subgraph SB["Supabase"]
        PG[("PostgreSQL")]
        ST[("Storage: meter-images")]
    end

    REPO -->|"HTTPS + bearer token"| MW
    DAPI -->|"HTTPS + bearer token"| MW
    SV -->|"PostgREST + RPC, service role"| PG
    SV --> ST
```

| Component | Stack | Talks to |
|---|---|---|
| Officer app | Flutter, Riverpod, go_router, dio, Hive, camera, geolocator, flutter_secure_storage | Backend REST API only |
| Dashboard | React 18, TypeScript, Vite, Tailwind, React Router, axios | Backend REST API only |
| Backend | FastAPI, Pydantic, supabase-py, onnxruntime, PyTorch, EasyOCR, OpenCV | Supabase PostgreSQL and Storage |
| Database | Supabase PostgreSQL with RLS on every table | Backend (service role) |
| Photo storage | Supabase Storage bucket `meter-images` | Backend |

### Backend layers

| Layer | Folder | Job |
|---|---|---|
| Routers | `app/routers/` | HTTP shape: paths, query parameters, role checks (`require_role`), pagination headers |
| Services | `app/services/` | Business rules: access scoping, validation, anomalies, review routing, notifications, audit |
| Workflow functions | `database/migrations/015_*.sql` | Transactions that touch several tables: ingest, approve, reject, LCR decision |
| ML | `app/ml/meter_reader/`, `app/ml/` | Photo → reading. No database access |
| Models | `app/models/` | Pydantic request/response types and enums shared by all routers |

Every response carries an `X-Request-ID` header. Errors use one envelope: `{"detail": {"success": false, "status_code", "message", "errors", "timestamp"}}`. List endpoints return a JSON array with `X-Total-Count`, `X-Page` and `X-Page-Size` headers.

## Data model

```mermaid
erDiagram
    users ||--o{ officer_assignments : "is assigned"
    consumers ||--o{ officer_assignments : "assigned to"
    users ||--o{ meter_readings : "submits"
    consumers ||--o{ meter_readings : "has"
    meter_readings ||--o{ meter_images : "has photos"
    meter_readings ||--o| ocr_results : "photo check"
    meter_readings ||--o{ anomalies : "flagged by"
    meter_readings ||--o{ lcr_cases : "reviewed in"
    anomalies ||--o{ lcr_cases : "opened by"
    meter_readings ||--o| sync_queue : "synced via"
    meter_readings ||--o| reading_ai_feedback : "AI suggestion outcome"
    users ||--o{ notifications : "receives"
    users ||--o{ audit_logs : "acts"
    users ||--o{ password_reset_tokens : "requests"

    users {
        uuid id PK
        text email UK
        text role "admin | officer | lcr"
        bool is_active
        int token_version
    }
    consumers {
        uuid id PK
        text consumer_number UK
        text meter_number UK
        text meter_type "digital | electromechanical"
        numeric previous_reading "approved baseline"
        uuid baseline_reading_id
        timestamptz deleted_at "archived"
    }
    officer_assignments {
        uuid officer_id FK
        uuid consumer_id FK
        bool is_active
    }
    meter_readings {
        uuid id PK
        uuid client_reading_id UK "from the device"
        uuid consumer_id FK
        uuid officer_id FK
        numeric reading_value
        numeric original_reading_value "before correction"
        numeric units_consumed
        text reading_status "pending | review | completed | rejected"
        timestamptz captured_at
    }
    meter_images {
        uuid id PK
        uuid reading_id FK
        text storage_path
        text image_quality "ok | blur | reflection | irrelevant"
        text ai_classification "9 classes"
        text content_sha256
    }
    ocr_results {
        uuid id PK
        uuid reading_id FK "one per reading"
        text predicted_reading
        text status "success | low_confidence | failed | verified"
        text validation_status "match | mismatch | inconclusive | unsupported"
        jsonb raw_output
    }
    anomalies {
        uuid id PK
        uuid reading_id FK
        text anomaly_type
        text severity "low | medium | high"
        text status "pending | resolved"
    }
    lcr_cases {
        uuid id PK
        uuid reading_id FK
        uuid anomaly_id FK
        uuid assigned_to FK
        text status "pending | approved | rejected | revisit_required"
        numeric corrected_reading
    }
    sync_queue {
        uuid id PK
        uuid reading_id FK
        text device_id
        text sync_status "pending | success | failed"
        int retry_count
    }
    reading_ai_feedback {
        uuid reading_id FK "one per reading"
        text outcome "accepted | edited | rejected | not_offered | unavailable"
        text decision
        text suggested_reading
        text model_version
    }
```

Rules that the schema enforces:

- **History is never deleted by accident.** Readings, images, OCR results and anomalies reference their parents with `ON DELETE RESTRICT`. A consumer is archived (`deleted_at`), not deleted.
- **No duplicates.** `meter_readings.client_reading_id` is unique, and so are `ocr_results.reading_id`, `sync_queue.reading_id`, `anomalies (reading_id, anomaly_type)` and `reading_ai_feedback.reading_id`.
- **Valid values only.** Status, role, severity and type columns have `CHECK` constraints that match the Python enums in `app/models/enums.py`.
- **No direct client access.** RLS is on for every table with no policies; the `mv_*` functions can only be run by `service_role`.

Migrations are listed in [DEPLOYMENT.md](DEPLOYMENT.md#database).

## Life of a reading

```mermaid
flowchart TD
    A["Officer captures photo"] --> B{"AI suggestion<br/>/api/v1/ml/read-meter"}
    B -->|"auto_suggest / needs_confirmation / manual / error"| C["Officer confirms or types the reading"]
    C --> D[("Hive draft on device")]
    D -->|"online"| E["POST /sync/<br/>mv_ingest_reading"]
    E -->|"created"| F["status: pending"]
    E -->|"duplicate"| D2["return existing ids"]
    E -->|"conflict"| D3["409, server copy kept"]
    F --> G{"Consumption rules"}
    G -->|"negative or > 3× average"| R
    G -->|"ok"| H["POST /images/upload"]
    H --> I["POST /ocr/process/{image_id}"]
    I --> J{"Photo check"}
    J -->|"match / inconclusive / unsupported, good photo"| K["stays pending"]
    J -->|"mismatch, meter-number mismatch, poor photo"| R["status: review<br/>anomaly + LCR case<br/>notify LCR (and admins if high)"]
    K --> L{"Admin / LCR decision"}
    R --> L
    L -->|"approve (optional correction)"| M["status: completed<br/>baseline moves forward"]
    L -->|"reject"| N["status: rejected"]
    L -->|"LCR: revisit"| O["stays in review<br/>officer notified"]
```

Some points that the diagram can't show:

- The consumption rules run when the reading is created, before the photo exists, so a reading can already be in `review` when its photo arrives.
- The photo check is safe to run again. The result is stored once per reading (`ocr_results.reading_id` is unique) and re-processing updates it.
- If the photo check fails (model down, Storage unreachable), the sync row is marked `failed` and admins are notified. An admin can re-run failed items with `POST /sync/retry-failed`.
- A reviewer (admin or LCR) can enter the correct reading with `PUT /ocr/{id}/verify` while the reading is still `pending` or `review`. That sets `verified_reading` and marks the check `match`. If the value differs, `reading_value` is corrected and the officer's value is kept in `original_reading_value`. The machine's `predicted_reading` is never overwritten.

### Which photo-check engine runs

```mermaid
flowchart LR
    P["POST /ocr/process"] --> Q{"OCR_ENGINE"}
    Q -->|"meter_reader (default)"| R{"models loaded?"}
    R -->|"yes"| S["MeterReaderOCR<br/>detector + reader + classifier + verify"]
    R -->|"no"| T["AIService<br/>EasyOCR + digit model"]
    Q -->|"legacy"| T
    S --> U["OCRService<br/>status · validation · anomalies"]
    T --> U
```

`MeterReaderOCR` maps the model's decision onto the categories that `OCRService` already understood, so the database columns and the app didn't have to change:

| Model decision | Category | Result |
|---|---|---|
| `auto_suggest` | ok | compared with the officer's value: `match` or `mismatch` |
| `needs_confirmation` | mismatch | `inconclusive`, candidate kept for the reviewer |
| `manual`, severe blur | blur | `inconclusive` + image-quality anomaly |
| `manual`, drum counter | mismatch | `unsupported` |
| glare on an LCD | reflection | `inconclusive` + image-quality anomaly |

If `verify` finds the officer's own number in the photo, an inconclusive result becomes `match`. A failed verify on its own never marks a reading wrong.

## Notifications

Notifications are rows in the `notifications` table, shown in the dashboard. There is no push delivery.

| Event | Who is notified |
|---|---|
| Consumers assigned to an officer | that officer |
| A reading is routed to review | every LCR reviewer |
| A high-severity anomaly | every admin |
| A new LCR case is opened | every LCR reviewer |
| An LCR case is assigned | the assigned reviewer |
| An LCR decision (approved, rejected, revisit) | the officer who submitted the reading |
| Automatic photo processing failed | every admin |

Each notification has a `dedupe_key`, so retries and repeated processing don't notify twice.

## Authentication

```mermaid
sequenceDiagram
    participant C as App / dashboard
    participant A as /auth
    participant D as Any protected endpoint
    participant DB as users table

    C->>A: POST /auth/login (email, password)
    A->>DB: check bcrypt hash, is_active
    A-->>C: access token (8 h) + refresh token (30 d), both carry token_version
    C->>D: request + Bearer access token
    D->>DB: load user: active? same token_version? role?
    D-->>C: 200, or 401 / 403
    C->>A: POST /auth/refresh (when access expires)
    A-->>C: new access + refresh tokens
```

The role used for every check comes from the database, not from the token. Changing a password, resetting it or deactivating the user increments `token_version`, which revokes every earlier token. More in [backend/docs/SECURITY.md](../backend/docs/SECURITY.md).
