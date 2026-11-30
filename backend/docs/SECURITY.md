# Security model

## Tokens

| Token | `type` | Lifetime | Accepted by |
|---|---|---|---|
| access | `access` | `ACCESS_TOKEN_EXPIRE_MINUTES` (480) | every protected endpoint |
| refresh | `refresh` | `REFRESH_TOKEN_EXPIRE_DAYS` (30) | `POST /auth/refresh` only |

* Both carry `ver` = `users.token_version`. Password change, password reset
  and deactivation increment it, which revokes every earlier access *and*
  refresh token.
* `get_current_user` loads the user row on every request: inactive users
  are rejected immediately and the **role comes from the database**, not
  from the token.
* Logout is client-side (tokens deleted on the device). It does not bump
  `token_version`, because that would also sign the user out everywhere.
* Missing/invalid/expired token → **401** (`WWW-Authenticate: Bearer`);
  authenticated but not allowed → **403**; officers asking for another
  officer's records get **404** (no existence leak).

## Authorization matrix

| Endpoint | admin | lcr | officer |
|---|---|---|---|
| `POST /auth/register` | ✅ any role | ❌ | ❌ (public self-registration only if `ALLOW_PUBLIC_REGISTRATION`, always officer) |
| `/users/*` (create, list, update, deactivate) | ✅ | ❌ | ❌ |
| `GET /users/officers` | ✅ | ✅ | ❌ |
| `GET /users/{id}` | ✅ | self | self |
| `/assignments/*` | ✅ | ❌ | ❌ |
| `GET /consumers/`, search, get | ✅ all | ✅ all | assigned only |
| create / update / archive consumer | ✅ | ❌ | ❌ |
| `POST /readings/create`, `POST /sync/`, `/sync/bulk` | ✅ (create) | ❌ | assigned consumers |
| `GET /readings/…` (list, get, details, units, anomaly) | ✅ all | ✅ all | own readings |
| `PUT /readings/{id}` | ✅ (not completed/rejected) | ❌ | own, while `pending` |
| approve / reject reading | ✅ | ✅ | ❌ |
| `POST /readings/bulk-assign` | ✅ | ❌ | ❌ |
| `POST /images/upload` | ✅ | ❌ | own reading |
| `GET /images/` | ✅ | ✅ | ❌ |
| `GET /images/{id}` | ✅ | ✅ | own reading |
| `DELETE /images/{id}` | ✅ (not for approved readings) | ❌ | ❌ |
| `POST /ocr/process/{image_id}`, `GET /ocr/{reading_id}` | ✅ | ✅ | own reading |
| `PUT /ocr/{id}/verify` | ✅ | ✅ | ❌ |
| `POST /ocr/save` | ✅ | ❌ | ❌ |
| `/anomalies/*` | ✅ | ✅ | ❌ |
| `POST /lcr/` | ✅ | ❌ | ❌ |
| `GET /lcr/` | ✅ all | assigned to me + unassigned | ❌ |
| LCR approve / reject / revisit | ✅ | assigned to me or unassigned | ❌ |
| `/notifications/*` | own | own | own |
| `GET /sync/pending` | ✅ all | ✅ all | own |
| retry-failed / mark-synced / mark-failed | ✅ | ❌ | ❌ |
| `GET /dashboard` | ✅ | ✅ | ❌ |
| `GET /audit-logs/` | ✅ | ❌ | ❌ |

Tested in `tests/api/test_auth_and_access.py` (parametrised matrix + scoping
tests). The React dashboard mirrors this in `src/auth/roles.ts` for
navigation only; the server is authoritative.

## Database exposure

* The backend uses the **service-role** key. Migration 016 enables RLS on
  every table with no policies, so the public **anon** key cannot read or
  write anything through PostgREST.
* The workflow RPC functions (migration 015) are only executable by
  `service_role`.

## Passwords

* bcrypt via passlib (`bcrypt==4.0.1` pinned: passlib 1.7.4 is incompatible
  with bcrypt ≥ 4.1). Seed hashes made with pgcrypto `crypt(..., gen_salt('bf'))`
  verify correctly.
* Changing a password requires the current password.
* Reset: `POST /auth/forgot-password` always returns the same message;
  a 256-bit token is e-mailed and only its SHA-256 is stored; single use,
  `PASSWORD_RESET_EXPIRE_MINUTES` expiry; a successful reset revokes all
  sessions. Without `SMTP_HOST`/`SMTP_FROM` nothing is stored and the event
  is logged. **E-mail delivery was not tested end-to-end.**

## Dashboard token storage (trade-off)

The dashboard keeps the access and refresh tokens in `localStorage`. Any
script running on the dashboard origin can read them, so an XSS bug would
leak a 30-day refresh token. Mitigations in place: React escapes output, no
`dangerouslySetInnerHTML`, no third-party scripts, refresh tokens are
revocable via `token_version`.

Moving to httpOnly cookies would remove script access but needs, together:
the backend issuing `Set-Cookie` (Secure, HttpOnly, SameSite) on login /
refresh, cookie-based auth in `get_current_user`, CSRF protection for
state-changing requests, `allow_credentials` with an exact origin list, and
the dashboard and API on the same site (or a reverse proxy). The Flutter
app keeps using bearer tokens in secure storage. That migration was not
done here because a partial version would break authentication; it is the
recommended next step before exposing the dashboard to the internet.
