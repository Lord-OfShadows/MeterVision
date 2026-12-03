# MeterVision Admin Dashboard — Backend Integration

## Run locally

1. Start the FastAPI backend on port `8000`.
2. Create `.env` in this dashboard directory:

```env
VITE_API_BASE_URL=http://127.0.0.1:8000
```

3. Install and run:

```bash
npm install
npm run dev
```

Vite normally serves the dashboard at `http://localhost:5173`.

## Backend contract used by this dashboard

The dashboard calls the FastAPI routes below (not Supabase directly):

- `POST /auth/login`, `GET /auth/me`, refresh/logout/profile routes
- `/dashboard`
- `/users/`, `/users/officers`
- `/consumers/`, `/consumers/search`
- `/assignments/`
- `/readings/`, `/readings/{id}`, `/readings/{id}/details`, approve/reject routes
- `/images/`
- `/anomalies/`
- `/lcr/`
- `/sync/pending`
- `/notifications/`
- `/audit-logs/`
- `/health`

List APIs are expected to return JSON arrays with pagination headers (`X-Total-Count`,
`X-Page`, `X-Page-Size`), as implemented by the dashboard's API client.

## Database-schema compatibility

The SQL schema supplied for the current MeterVision database uses these names:

- `meter_readings.reading_status`
- `meter_images.image_quality`, `meter_images.ai_classification`
- `sync_queue.sync_status`
- `lcr_cases.created_at` and `reviewed_at`

Some API response models may expose friendlier names (`status`, `quality`,
`classification`, `updated_at`). The dashboard now normalizes the known pairs
at its API boundary, accepting either response shape. It does not query Supabase
directly and does not replace backend serialization or authorization.

## Data and authentication

- Use existing seeded/authenticated accounts for login.
- Bulk demo users with a NULL password hash are display/test data only and cannot log in.
- Use a development Supabase branch/project for demo records.
- Placeholder image URLs in demo SQL are not actual meter photographs and cannot validate OCR/ML.

## Troubleshooting

- `Network Error`: check the backend is running, the Vite `.env` URL is correct,
  and FastAPI CORS allows `http://localhost:5173`.
- `401`: sign in again and verify the account is active.
- `403`: verify the signed-in role has permission for that route.
- Empty consumer list for an officer: check active rows in `officer_assignments`.
- Empty dashboard: verify the database migrations, seed records, API filters, and role.
- Do not put Supabase service-role keys in this frontend. Only the FastAPI backend
  should hold privileged database credentials.
