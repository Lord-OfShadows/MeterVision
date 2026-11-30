-- =====================================================================
-- 013_protect_history.sql
--
-- Protects billing history and adds the columns the review workflow needs.
--
-- 1. Consumers are archived (soft-deleted) instead of hard-deleted:
--    consumers.deleted_at. The API never issues DELETE on consumers.
-- 2. Foreign keys that silently CASCADE-deleted history now RESTRICT, so
--    an accidental hard delete fails loudly instead of wiping readings,
--    images, OCR results, anomalies and LCR cases.
--      meter_readings.consumer_id   CASCADE  -> RESTRICT
--      meter_images.reading_id      CASCADE  -> RESTRICT
--      ocr_results.reading_id       CASCADE  -> RESTRICT
--      anomalies.reading_id         CASCADE  -> RESTRICT
--      lcr_cases.reading_id         CASCADE  -> RESTRICT
--    Left unchanged (operational data, not history):
--      officer_assignments.*  (CASCADE)   sync_queue.reading_id (CASCADE)
--      notifications.user_id (CASCADE)    audit_logs.user_id (SET NULL)
-- 3. meter_readings.officer_id was NOT NULL + ON DELETE SET NULL, which
--    contradict each other (deleting an officer always errored). Users are
--    deactivated, never deleted, so the FK becomes RESTRICT.
-- 4. Review/audit columns on meter_readings and consumer baseline pointer.
--
-- Non-destructive: no rows are deleted or rewritten except the backfill of
-- the NEW consumers.baseline_* columns, which only copies existing data.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 1. Consumer archival
-- ---------------------------------------------------------------------
ALTER TABLE consumers
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;

-- Baseline pointer: which approved reading the current previous_reading
-- came from and when it was captured. Used to avoid moving the baseline
-- backwards when readings are approved out of order.
ALTER TABLE consumers
    ADD COLUMN IF NOT EXISTS baseline_reading_id UUID,
    ADD COLUMN IF NOT EXISTS baseline_captured_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_consumers_active
    ON consumers(is_active)
    WHERE deleted_at IS NULL;

-- ---------------------------------------------------------------------
-- 2/3. Referential actions
-- ---------------------------------------------------------------------
ALTER TABLE meter_readings
    DROP CONSTRAINT IF EXISTS meter_readings_consumer_id_fkey,
    ADD CONSTRAINT meter_readings_consumer_id_fkey
        FOREIGN KEY (consumer_id) REFERENCES consumers(id) ON DELETE RESTRICT;

ALTER TABLE meter_readings
    DROP CONSTRAINT IF EXISTS meter_readings_officer_id_fkey,
    ADD CONSTRAINT meter_readings_officer_id_fkey
        FOREIGN KEY (officer_id) REFERENCES users(id) ON DELETE RESTRICT;

ALTER TABLE meter_images
    DROP CONSTRAINT IF EXISTS meter_images_reading_id_fkey,
    ADD CONSTRAINT meter_images_reading_id_fkey
        FOREIGN KEY (reading_id) REFERENCES meter_readings(id) ON DELETE RESTRICT;

ALTER TABLE ocr_results
    DROP CONSTRAINT IF EXISTS ocr_results_reading_id_fkey,
    ADD CONSTRAINT ocr_results_reading_id_fkey
        FOREIGN KEY (reading_id) REFERENCES meter_readings(id) ON DELETE RESTRICT;

ALTER TABLE anomalies
    DROP CONSTRAINT IF EXISTS anomalies_reading_id_fkey,
    ADD CONSTRAINT anomalies_reading_id_fkey
        FOREIGN KEY (reading_id) REFERENCES meter_readings(id) ON DELETE RESTRICT;

ALTER TABLE lcr_cases
    DROP CONSTRAINT IF EXISTS lcr_cases_reading_id_fkey,
    ADD CONSTRAINT lcr_cases_reading_id_fkey
        FOREIGN KEY (reading_id) REFERENCES meter_readings(id) ON DELETE RESTRICT;

-- ---------------------------------------------------------------------
-- 4. Review columns
-- ---------------------------------------------------------------------
ALTER TABLE meter_readings
    ADD COLUMN IF NOT EXISTS reviewed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS review_remarks TEXT,
    -- value the officer originally entered, kept when a reviewer corrects it
    ADD COLUMN IF NOT EXISTS original_reading_value NUMERIC(10,2);

ALTER TABLE lcr_cases
    ADD COLUMN IF NOT EXISTS reviewed_by UUID REFERENCES users(id) ON DELETE SET NULL;

-- Ordering index used by baseline / consumption-history queries.
CREATE INDEX IF NOT EXISTS idx_readings_consumer_captured
    ON meter_readings(consumer_id, captured_at DESC);

-- ---------------------------------------------------------------------
-- Backfill the baseline pointer only where it is unambiguous: the
-- consumer's previous_reading equals its most recent approved reading.
-- Consumers without such a match keep NULL (the next approval sets it).
-- ---------------------------------------------------------------------
WITH latest AS (
    SELECT DISTINCT ON (consumer_id)
        consumer_id,
        id,
        reading_value,
        COALESCE(captured_at, created_at) AS captured
    FROM meter_readings
    WHERE reading_status = 'completed'
    ORDER BY consumer_id, COALESCE(captured_at, created_at) DESC
)
UPDATE consumers c
SET baseline_reading_id = latest.id,
    baseline_captured_at = latest.captured
FROM latest
WHERE latest.consumer_id = c.id
  AND c.baseline_reading_id IS NULL
  AND c.previous_reading = latest.reading_value;

COMMIT;
