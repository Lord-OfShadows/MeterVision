-- =====================================================================
-- 012_auth_hardening.sql
--
-- * users.token_version: every JWT carries the version it was issued
--   with. Bumping it (password change / reset / deactivation) revokes all
--   previously issued access and refresh tokens.
-- * password_reset_tokens: single-use, expiring reset tokens. Only a
--   SHA-256 hash of the token is stored.
--
-- Non-destructive: adds a column with a default and a new table.
-- =====================================================================

BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL
        REFERENCES users(id)
        ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_password_reset_user
    ON password_reset_tokens(user_id);

COMMIT;
