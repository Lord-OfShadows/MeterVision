-- =====================================================================
-- 016_enable_rls.sql
--
-- All application tables are accessed exclusively by the FastAPI backend
-- with the Supabase service-role key, which bypasses Row Level Security.
-- Neither the React dashboard nor the Flutter app talks to Supabase
-- directly.
--
-- Without RLS, anyone holding the project's anon key could read and write
-- every table (including users.password_hash) through the auto-generated
-- PostgREST API. Enabling RLS with NO policies denies anon/authenticated
-- access while leaving the backend unaffected.
--
-- If you later add direct client access, write explicit policies first.
-- =====================================================================

BEGIN;

ALTER TABLE users                  ENABLE ROW LEVEL SECURITY;
ALTER TABLE consumers              ENABLE ROW LEVEL SECURITY;
ALTER TABLE officer_assignments    ENABLE ROW LEVEL SECURITY;
ALTER TABLE meter_readings         ENABLE ROW LEVEL SECURITY;
ALTER TABLE meter_images           ENABLE ROW LEVEL SECURITY;
ALTER TABLE ocr_results            ENABLE ROW LEVEL SECURITY;
ALTER TABLE anomalies              ENABLE ROW LEVEL SECURITY;
ALTER TABLE lcr_cases              ENABLE ROW LEVEL SECURITY;
ALTER TABLE notifications          ENABLE ROW LEVEL SECURITY;
ALTER TABLE sync_queue             ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs             ENABLE ROW LEVEL SECURITY;
ALTER TABLE password_reset_tokens  ENABLE ROW LEVEL SECURITY;

COMMIT;
