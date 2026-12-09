# Deployment

How to configure, release and roll back MeterVision. For the overall design see [ARCHITECTURE.md](ARCHITECTURE.md).

## Release order

```mermaid
flowchart LR
    B["1. Back up the database"] --> M["2. Apply new migrations"]
    M --> API["3. Deploy the backend"]
    API --> H{"4. /health ok?"}
    H -->|"yes"| D["5. Deploy the dashboard"]
    D --> A["6. Release the app"]
    H -->|"no"| R["Roll back the backend<br/>(migrations stay)"]
```

Every migration is additive and can be re-run, so the old backend keeps working on the new schema. That's why migrations go first and the backend can be rolled back on its own.

## Backend configuration

All settings live in `backend/app/core/config.py` and are read from the environment or `backend/.env`. Never commit `.env` (it is in `.gitignore`), and never bake it into the Docker image.

### Required

| Variable | Meaning |
|---|---|
| `SUPABASE_URL` | `https://<project>.supabase.co` |
| `SUPABASE_SERVICE_KEY` | Service-role key. The backend needs it because RLS blocks every other key |
| `JWT_SECRET` | Signing key for access and refresh tokens. At least 32 random characters; shorter is refused in production |

### App and security

| Variable | Default | Meaning |
|---|---|---|
| `ENVIRONMENT` | `development` | `development`, `test`, `staging` or `production`. Production refuses `DEBUG=true` and a short `JWT_SECRET`. Development also allows CORS from any `localhost` port (for Flutter web) |
| `DEBUG` | `false` | |
| `LOG_LEVEL` | `INFO` | JSON logs on stdout |
| `CORS_ORIGINS` | `["http://localhost:3000","http://localhost:5173","http://localhost:8501"]` | JSON list. Add the dashboard's real origin |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `480` | |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `30` | |
| `ALLOW_PUBLIC_REGISTRATION` | `false` | When true, anyone can register, always as an officer |
| `SUPABASE_ANON_KEY` | empty | Not used for data access |

### Storage and uploads

| Variable | Default | Meaning |
|---|---|---|
| `STORAGE_BUCKET` | `meter-images` | Create this bucket in Supabase Storage first |
| `STORAGE_PUBLIC_BUCKET` | `true` | Set `false` for a private bucket; responses then carry signed URLs |
| `STORAGE_SIGNED_URL_TTL_SECONDS` | `3600` | Lifetime of those signed URLs |
| `MAX_IMAGE_SIZE_MB` | `10` | Larger uploads get 413. The app checks the same limit |

### Meter-reading model

| Variable | Default | Meaning |
|---|---|---|
| `METER_READER_ENABLED` | `true` | `false` turns off the model: `/api/v1/ml/read-meter` answers 503 and the photo check uses legacy OCR |
| `METER_READER_PRELOAD` | `true` | Load the models at startup instead of on the first request |
| `METER_READER_DIR` | empty (= `models/meter_reader`) | Model folder. Set `models/meter_reader_r2` to roll back to the previous models |
| `METER_READER_THRESHOLDS_JSON` | empty | Override decision thresholds from `model_registry.json`. Read from the process environment only, not from `.env` |
| `OCR_ENGINE` | `meter_reader` | Engine for the post-submit photo check. `legacy` = EasyOCR + digit model |

### Legacy OCR and validation

| Variable | Default | Meaning |
|---|---|---|
| `PRELOAD_MODELS` | `true` | Load EasyOCR + digit model at startup. EasyOCR downloads ~100 MB of weights on first use |
| `OCR_LOW_CONFIDENCE` | `0.70` | Legacy OCR: minimum confidence for `success` |
| `OCR_MATCH_TOLERANCE` | `1.0` | kWh difference that still counts as a match |
| `DIGIT_MODEL_MIN_CONFIDENCE` | `0.55` | Legacy digit model considered at all |
| `DIGIT_MODEL_OVERRIDE_CONFIDENCE` | `0.90` | Legacy digit model may override uncorroborated OCR |
| `OCR_MAX_IMAGE_SIDE` | `0` | Downscale the whole-photo EasyOCR pass (0 = off) |
| `BLUR_THRESHOLD` | `60` | Laplacian variance of the reading crop |

### Anomalies and sync

| Variable | Default | Meaning |
|---|---|---|
| `ANOMALY_MULTIPLIER` | `3.0` | High consumption = units above this × recent average |
| `ANOMALY_MIN_HISTORY` | `3` | Approved readings needed before that rule applies |
| `ANOMALY_HISTORY_WINDOW` | `6` | How many approved readings make the average |
| `MAX_SYNC_RETRIES` | `5` | Retry budget for failed sync items. The app uses the same number |
| `MAX_SYNC_BATCH_SIZE` | `50` | Maximum items per `POST /sync/bulk` |
| `DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE` | `20` / `100` | List endpoints |

### Password-reset e-mail (optional)

| Variable | Default | Meaning |
|---|---|---|
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS` | empty, `587`, …, `true` | Without `SMTP_HOST` and `SMTP_FROM`, forgot-password answers normally but sends nothing |
| `PASSWORD_RESET_URL` | empty | Link in the e-mail, e.g. `https://dashboard.example.com/reset-password` |
| `PASSWORD_RESET_EXPIRE_MINUTES` | `30` | |

`FCM_SERVER_KEY` is accepted but ignored: push delivery isn't implemented.

## Database

Apply the migrations **in order** in the Supabase SQL editor or with `psql`. Each file is one transaction and can be re-run.

```bash
cd backend
for f in database/migrations/*.sql; do psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"; done
```

| Migration | What it does | Notes |
|---|---|---|
| `001`–`011` | Original schema: users, consumers, assignments, readings, images, OCR results, anomalies, LCR cases, notifications, sync queue, audit logs | |
| `012_auth_hardening` | `users.token_version`, `password_reset_tokens` | |
| `013_protect_history` | Consumer archiving, history foreign keys → `RESTRICT`, review columns, consumer baseline pointer | No rows deleted |
| `014_validation_sync_audit` | `client_reading_id`, OCR validation columns, image hash and crop columns, de-duplication indexes | **Stops with a message** if duplicates exist. Fix them by hand with the query it prints, then re-run. It never deletes |
| `015_workflow_functions` | `mv_ingest_reading`, `mv_approve_reading`, `mv_reject_reading`, `mv_lcr_decide`, `mv_audit`; executable by `service_role` only | |
| `016_enable_rls` | RLS on every table, no policies | After this the anon key can't read anything |
| `017_reading_ai_feedback` | `reading_ai_feedback` table + `mv_record_ai_feedback` | Order with the backend doesn't matter: without it, the backend logs `ai_feedback.record_failed` and carries on |

For an existing database:

1. Take a backup (Supabase → Database → Backups, or `pg_dump`).
2. Run the migrations you haven't applied yet, in order.
3. Deploy the backend.

`database/seed_data.sql` is **development only**. It creates known logins with known passwords.

## Backend

### Docker

```bash
docker build -t metervision-backend backend/
docker run --env-file backend/.env -p 8000:8000 metervision-backend
```

- The image is `python:3.11-slim` with CPU-only PyTorch, runs as a non-root user, and has a `HEALTHCHECK` on `/health` (120 s start period).
- Add `--build-arg PREFETCH_EASYOCR=1` to bake the EasyOCR weights into the image, so containers don't download them at startup.
- One uvicorn worker per container. Each worker loads its own models (about 1 GB of RAM, plan for 2 GB). Scale with more containers.

### Without Docker

```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

### Health check

`GET /health` (no auth) answers once the models have loaded (about 15 s):

```json
{
  "status": "ok",
  "version": "1.1.0",
  "environment": "production",
  "models": {"easyocr": "loaded", "digit_model": "loaded", "meter_reader": "loaded"}
}
```

`status` is `degraded` if EasyOCR or the meter-reading model failed to load, or the legacy digit model is missing. The API still starts. If the meter reader failed, `/api/v1/ml/read-meter` answers 503 and the app falls back to manual entry.

## Dashboard

```bash
cd dashboard
echo "VITE_API_BASE_URL=https://api.example.com" > .env
npm ci
npm run build        # static files in dist/
```

`VITE_API_BASE_URL` is read at **build time**. Serve `dist/` from any static host and route every unknown path to `index.html` (the app uses client-side routing). Add the dashboard's origin to the backend's `CORS_ORIGINS`.

## Officer app

```bash
cd app
flutter build apk --release --dart-define=API_BASE_URL=https://api.example.com
```

- Release builds only allow HTTPS. Plain HTTP is allowed just for the development hosts in `android/app/src/main/res/xml/network_security_config.xml` (emulator `10.0.2.2`, `127.0.0.1`, `localhost`). Add your LAN IP there to test on a physical phone against a laptop.
- Hive and secure storage are wiped on reinstall. Make sure officers sync before reinstalling the app.

## Rollback

| What | How |
|---|---|
| Meter-reading models | `METER_READER_DIR=models/meter_reader_r2`, restart |
| Post-submit photo check | `OCR_ENGINE=legacy`, restart |
| AI suggestion endpoint | `METER_READER_ENABLED=false`, restart. The app falls back to manual entry |
| Backend release | Deploy the previous image. Migrations stay; they are backwards-compatible |
| Migration 017 | `DROP FUNCTION IF EXISTS mv_record_ai_feedback(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT[], NUMERIC, NUMERIC, NUMERIC); DROP TABLE IF EXISTS reading_ai_feedback;` |

## Before going live

- [ ] Every migration applied; `seed_data.sql` **not** applied.
- [ ] `ENVIRONMENT=production`, a fresh 32+ character `JWT_SECRET`, `DEBUG=false`.
- [ ] Any key that was ever shared or committed has been rotated in Supabase.
- [ ] `CORS_ORIGINS` lists only the real dashboard origin.
- [ ] Storage bucket created; private bucket + `STORAGE_PUBLIC_BUCKET=false` if photos must not be public.
- [ ] `/health` returns `ok` with all three models `loaded`.
- [ ] The first admin account created, and the seed accounts absent. With public registration off, create the first admin in SQL with a pgcrypto hash (`crypt('<password>', gen_salt('bf'))`, which the backend's bcrypt check accepts). Every later account is created by an admin through the API.
- [ ] Backend and dashboard served over HTTPS.
