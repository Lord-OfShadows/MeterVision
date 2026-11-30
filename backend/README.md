# MeterVision backend

FastAPI + Supabase (PostgreSQL + Storage) + EasyOCR / PyTorch.

## 1. Requirements

- Python **3.10 – 3.12** (3.11 recommended; numpy 1.26 has no official 3.13 wheels)
- A Supabase project (database + a Storage bucket, default `meter-images`)
- ~2 GB RAM per worker (EasyOCR + torch)

```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
# CPU-only torch (the default PyPI wheels bundle CUDA):
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
cp .env.example .env        # then fill in real values
```

EasyOCR downloads its detector/recogniser weights (~100 MB) from GitHub on
first use into `~/.EasyOCR`. With `PRELOAD_MODELS=true` this happens at
startup (failures are logged and reported by `/health`; startup continues).

## 2. Database migrations

Apply **in order** in the Supabase SQL editor (or `psql`). Migrations
001–011 are the original schema; 012–016 were added by the hardening work.

| File | What it does | Destructive? |
|---|---|---|
| `012_auth_hardening.sql` | `users.token_version`, `password_reset_tokens` | no |
| `013_protect_history.sql` | consumer archival column, history FKs → `RESTRICT`, fixes `officer_id NOT NULL + SET NULL`, review columns, consumer baseline pointer (+ backfill of the new columns only) | no rows deleted |
| `014_validation_sync_audit.sql` | `client_reading_id`, OCR validation columns, image hash/crop columns, de-dup unique indexes | **aborts** with a message if duplicates exist; never deletes |
| `015_workflow_functions.sql` | transactional RPC functions (ingest / approve / reject / LCR decide / audit); EXECUTE revoked from `anon`/`authenticated` | no |
| `016_enable_rls.sql` | enables RLS on every table (backend uses the service-role key, which bypasses RLS) | no |

```bash
for f in database/migrations/01[2-6]_*.sql; do psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"; done
```

Safe plan for an existing database:
1. Take a backup (Supabase → Database → Backups, or `pg_dump`).
2. Run 012 → 016. Each file is one transaction and can be re-run.
3. If 014 aborts, run the query it prints, merge/remove the duplicates
   yourself, and re-run 014.
4. Deploy the new backend, then the dashboard and app.

After 016, nothing can read the tables with the **anon** key. If you ever
add direct client access to Supabase, write RLS policies first.

`seed_data.sql` (development only) can be applied after the migrations.
Seed logins: `seed.admin@pspcl.com / Admin@123`, `officer@pspcl.com /
Officer@123`, `lcr@pspcl.com / Lcr@123` — never load it in production.

## 3. Run

```bash
uvicorn app.main:app --reload --port 8000
curl localhost:8000/health
```

Docker (not built in the hardening environment — Docker Hub was not
reachable there; build and smoke-test it yourself):

```bash
docker build -t metervision-backend backend/
docker run --env-file backend/.env -p 8000:8000 metervision-backend
```

## 4. Tests

```bash
pip install -r requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
pytest tests/unit                       # no external services

# API + SQL tests need a THROWAWAY PostgreSQL 14+ server (never production).
# They create database `metervision_pytest`, apply all migrations + seed,
# and roll back every test.
MV_TEST_PG_DSN="host=localhost port=5432 user=postgres password=..." pytest
```

The API tests replace the Supabase client with `tests/fakes/pg_client.py`,
which executes the same PostgREST-style builder calls as SQL. It covers the
real schema, constraints and RPC functions, but not PostgREST itself:
smoke-test against your Supabase project after deploying (especially the
`consumers!inner(...)` embedded filters and RPC calls).

## 5. Roles

See [docs/SECURITY.md](docs/SECURITY.md) for the authorization matrix and
token model, and [docs/ML_PIPELINE.md](docs/ML_PIPELINE.md) for the OCR
pipeline, thresholds, limitations and evaluation.

Accounts are created by admins (`POST /users/` or `POST /auth/register`
with an admin token). Officers only see consumers assigned to them:
assign with `POST /assignments/ {"officer_id": ..., "consumer_ids": [...]}`.

## 6. Logging

JSON lines on stdout (`app/core/logging.py`), one `request_id` per request
(also returned as `X-Request-ID`). Passwords, tokens and secrets are
redacted; consumer PII is not logged (IDs only).
