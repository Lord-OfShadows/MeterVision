# MeterVision dashboard

The web console for admins and LCR reviewers. It shows what is happening in the field, lets reviewers approve, reject or correct readings, and lets admins manage officers and their consumer assignments. Field officers use the mobile app and can't sign in here.

## Highlights

- **Talks only to the FastAPI backend**, never to Supabase. No service keys in the browser.
- **Role-aware navigation.** `src/auth/roles.ts` hides the pages a role can't open. The server still checks every call and answers 403 if it isn't allowed.
- **Server-side paging.** List endpoints return a JSON array plus `X-Total-Count`, `X-Page` and `X-Page-Size` headers; `src/api/client.ts` turns those into pages.
- **Tolerant of response shapes.** `src/utils/apiNormalizers.ts` accepts both the database column names (`reading_status`, `image_quality`, …) and the friendlier API names (`status`, `quality`, …).
- **No UI framework.** React 18 + TypeScript + Vite + Tailwind + React Router + axios, nothing else at runtime.

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        L["Login"] --> AC["AuthContext<br/>tokens in localStorage"]
        AC --> PR["ProtectedRoute<br/>+ roles.ts"]
        PR --> LAY["DashboardLayout<br/>Sidebar · Topbar"]
        LAY --> P["Pages"]
        P --> API["src/api/*"]
        API --> CL["apiClient (axios)<br/>Bearer token · 20 s timeout"]
    end
    CL -->|"REST"| BE["FastAPI backend"]
    CL -.->|"401"| AC
```

A 401 from any call clears the session and sends the user back to the login page. There is no automatic token refresh, so a session lasts as long as the access token (8 hours by default).

## Pages

| Route | Page | Roles | Backend calls |
|---|---|---|---|
| `/login` | Login | — | `POST /auth/login`, `GET /health` |
| `/` | Overview: counts, daily trend, filters by date, subdivision, officer | admin, LCR | `GET /dashboard` |
| `/readings` | Readings list, approve / reject | admin, LCR | `GET /readings/`, `POST /readings/{id}/approve`, `…/reject` |
| `/readings/:id` | Reading detail: photo, AI check, AI suggestion feedback, anomalies | admin, LCR | `GET /readings/{id}/details` |
| `/images` | Meter photos | admin, LCR | `GET /images/`, `GET /images/{id}` |
| `/sync` | Server sync queue, mark synced / failed | admin, LCR (actions: admin) | `GET /sync/pending`, `POST /sync/mark-synced/{id}`, `…/mark-failed/{id}` |
| `/anomalies` | Anomalies, resolve | admin, LCR | `GET /anomalies/`, `PUT /anomalies/{id}` |
| `/lcr` | LCR cases: approve (with optional corrected reading), reject, revisit | admin, LCR | `GET /lcr/`, `PUT /lcr/{id}/approve`, `…/reject`, `…/revisit` |
| `/consumers` | Consumer list (read-only) | admin, LCR | `GET /consumers/` |
| `/officers` | Officers and their assignments, assign consumers | admin | `GET /users/`, `GET /assignments/`, `POST /assignments/` |
| `/audit` | Audit log | admin | `GET /audit-logs/` |
| `/notifications` | Own notifications, mark read | admin, LCR | `GET /notifications/`, `PUT /notifications/{id}`, `PUT /notifications/read-all` |
| `/profile` | Own profile, change password | admin, LCR | `GET /auth/me`, `PUT /auth/profile`, `PUT /auth/password` |

### Reviewing a flagged reading

```mermaid
sequenceDiagram
    actor R as LCR reviewer
    participant D as Dashboard
    participant API as Backend

    R->>D: open LCR cases
    D->>API: GET /lcr/
    R->>D: open the reading
    D->>API: GET /readings/{id}/details
    API-->>D: reading, photo URL, AI check, anomalies, ai_feedback
    R->>D: approve (optionally with corrected reading), reject, or revisit
    D->>API: PUT /lcr/{id}/approve | reject | revisit
    API-->>D: case updated, reading completed / rejected / still in review
    Note over API: the officer is notified of the decision
```

## Setup

Requires Node 18+ and a running backend.

```bash
cd dashboard
echo "VITE_API_BASE_URL=http://127.0.0.1:8000" > .env    # default if unset
npm ci
npm run dev                                              # http://localhost:5173
```

The backend's `CORS_ORIGINS` must include the dashboard's origin (`http://localhost:5173` is in the default list).

| Script | What it does |
|---|---|
| `npm run dev` | Vite dev server with hot reload |
| `npm run build` | Type-check (`tsc -b`) and build static files into `dist/` |
| `npm run preview` | Serve the built `dist/` locally |
| `npm run lint` | ESLint |

For production builds, `VITE_API_BASE_URL` is baked in at build time. See [docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md#dashboard).

## Layout

```
src/
  api/          one file per resource (auth, readings, lcr, sync, ...) + client.ts
  auth/         roles.ts: which role may open which page
  components/   Sidebar, Topbar, KpiCard, Pager, Modal, StatusBadge, ...
  context/      AuthContext (session and tokens), ToastContext
  hooks/        useAuth
  layouts/      DashboardLayout (sidebar + top bar + routed content)
  pages/        one file per route
  types/        TypeScript types for API requests and responses
  utils/        formatting, response normalisers, profile API
```

## Troubleshooting

| Symptom | Check |
|---|---|
| `Network Error` | Backend running? `VITE_API_BASE_URL` correct? Dashboard origin in the backend's `CORS_ORIGINS`? |
| Sent back to login | The access token expired or the account was deactivated. Sign in again |
| 403 on a page | That role isn't allowed to make the call (see [SECURITY.md](../backend/docs/SECURITY.md#authorization-matrix)) |
| "Field officers sign in through the mobile app" | Officer accounts can't use the dashboard, by design |
| Empty overview | Migrations applied? Any readings in the date range? |

## Known limitations

- Tokens are kept in `localStorage`, so an XSS bug could leak them. See [SECURITY.md](../backend/docs/SECURITY.md#dashboard-token-storage-trade-off) for the trade-off and the planned move to httpOnly cookies.
- No automatic token refresh; reviewers sign in again after 8 hours.
- Consumers and officers can't be created or edited here yet. Use the API (`POST /consumers/`, `POST /users/`).
