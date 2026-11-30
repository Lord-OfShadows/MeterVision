# MeterVision Dashboard - Backend Integration

Aligned to the hardened MeterVision FastAPI backend (version 1.1.0, migrations 001–016).

## Run

1. Start the FastAPI backend, normally at `http://127.0.0.1:8000`.
2. Copy `.env.example` to `.env` and set `VITE_API_BASE_URL`.
3. `npm install`
4. `npm run dev` (Vite serves on `http://localhost:5173`, which is the origin the backend allows by default in `CORS_ORIGINS`).

## Who can sign in

| Role | Dashboard |
|---|---|
| admin | everything, including Officers & Assignments and Audit Logs |
| lcr | readings, images, anomalies, LCR cases, consumers, notifications; sync queue read-only |
| officer | **cannot sign in**: field officers use the mobile app |

Navigation mirrors the backend authorization matrix (`backend/docs/SECURITY.md`) in `src/auth/roles.ts`. The server stays authoritative and still returns 403.

## Backend modules used

`/auth`, `/dashboard`, `/readings`, `/images`, `/anomalies`, `/lcr`, `/consumers`, `/users`, `/assignments`, `/notifications`, `/sync`, `/audit-logs`.
OCR results are shown from `/readings/{id}/details`.

## Changes for the hardened backend

- **Paging.** List endpoints return 20 rows by default, with the total in `X-Total-Count`. Meter Readings, Image Verification and Audit Logs page through results (`src/components/Pager.tsx`). Short lists ask for the maximum page size (100).
- **Real error messages.** The backend's reason (for example "reading 100 is lower than the previous approved reading 12620") is shown instead of "Action failed".
- **Corrected reading.** Approving a reading or an LCR case can include a corrected value. The backend keeps the officer's original in `original_reading_value`.
- **LCR Revisit.** New decision that keeps the case open and sends the reading back for review. Remarks are required.
- **Officers & Assignments** (admin). Assign or remove consumers per officer. Officers only see assigned consumers in the app.
- **Audit Logs** (admin). Logins, submissions, approvals, rejections and LCR decisions, filterable by action and record type.
- **Reading detail.** Shows the consumer and meter, the AI reading with match/mismatch against the officer's value, confidence, blur and glare scores, all anomalies, and the LCR case.
- **Image Verification.** A paged gallery of uploaded photos with a quality filter, instead of lookup by image ID only.
- Request bodies match the backend models: approve/reject send `remarks` and `corrected_reading`, and no longer send `status`.
