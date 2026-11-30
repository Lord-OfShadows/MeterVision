-- =====================================================================
-- 014_validation_sync_audit.sql
--
-- Columns and constraints for:
--   * OCR-vs-officer validation (ocr_results)
--   * distinct image sharpness measurements + storage path (meter_images)
--   * anomaly de-duplication (anomalies)
--   * notification de-duplication (notifications)
--   * idempotent offline sync (meter_readings.client_reading_id, sync_queue)
--   * one open LCR case per reading (lcr_cases)
--   * structured audit metadata (audit_logs)
--
-- Unique constraints are only added after checking that existing data
-- does not violate them. If duplicates exist the migration ABORTS with a
-- message and the query to inspect them - it never deletes rows itself.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- Pre-flight duplicate checks (abort instead of deleting data)
-- ---------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM anomalies
        GROUP BY reading_id, anomaly_type HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION
            'Duplicate anomalies per (reading_id, anomaly_type) exist. Inspect with: '
            'SELECT reading_id, anomaly_type, COUNT(*) FROM anomalies '
            'GROUP BY 1,2 HAVING COUNT(*) > 1; then merge/remove them and re-run.';
    END IF;

    IF EXISTS (
        SELECT 1 FROM sync_queue
        GROUP BY reading_id HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION
            'Multiple sync_queue rows per reading_id exist. Inspect with: '
            'SELECT reading_id, COUNT(*) FROM sync_queue GROUP BY 1 HAVING COUNT(*) > 1; '
            'keep one row per reading and re-run.';
    END IF;

    IF EXISTS (
        SELECT 1 FROM lcr_cases
        WHERE status IN ('pending', 'revisit_required')
        GROUP BY reading_id HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION
            'More than one open LCR case per reading exists. Inspect with: '
            'SELECT reading_id, COUNT(*) FROM lcr_cases WHERE status IN '
            '(''pending'',''revisit_required'') GROUP BY 1 HAVING COUNT(*) > 1;';
    END IF;
END
$$;

-- ---------------------------------------------------------------------
-- Idempotent sync
-- ---------------------------------------------------------------------
ALTER TABLE meter_readings
    ADD COLUMN IF NOT EXISTS client_reading_id UUID;

-- New column: all existing rows are NULL, and NULLs never collide.
CREATE UNIQUE INDEX IF NOT EXISTS uq_readings_client_reading_id
    ON meter_readings(client_reading_id);

ALTER TABLE sync_queue
    ADD COLUMN IF NOT EXISTS client_reading_id UUID,
    ADD COLUMN IF NOT EXISTS last_error TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sync_queue_reading
    ON sync_queue(reading_id);

-- ---------------------------------------------------------------------
-- Images
--   blur_score       : Laplacian variance of the FULL photo, at upload.
--   crop_blur_score  : Laplacian variance of the READING CROP, from OCR.
-- ---------------------------------------------------------------------
ALTER TABLE meter_images
    ADD COLUMN IF NOT EXISTS storage_path TEXT,
    ADD COLUMN IF NOT EXISTS crop_blur_score FLOAT,
    ADD COLUMN IF NOT EXISTS glare_ratio FLOAT,
    ADD COLUMN IF NOT EXISTS width INTEGER,
    ADD COLUMN IF NOT EXISTS height INTEGER,
    -- SHA-256 of the uploaded bytes: a retried upload of the same photo
    -- returns the existing row instead of storing a duplicate.
    ADD COLUMN IF NOT EXISTS content_sha256 VARCHAR(64);

CREATE UNIQUE INDEX IF NOT EXISTS uq_meter_images_reading_content
    ON meter_images(reading_id, content_sha256);

-- ---------------------------------------------------------------------
-- OCR validation
-- ---------------------------------------------------------------------
ALTER TABLE ocr_results
    -- outcome of comparing OCR with the officer-entered reading
    ADD COLUMN IF NOT EXISTS validation_status VARCHAR(20)
        CHECK (validation_status IN (
            'pending', 'match', 'mismatch', 'inconclusive', 'unsupported'
        )),
    ADD COLUMN IF NOT EXISTS officer_reading NUMERIC(10,2),
    ADD COLUMN IF NOT EXISTS reading_difference NUMERIC(12,2),
    -- quality verdict from the classifier: ok | blur | reflection | mismatch | irrelevant
    ADD COLUMN IF NOT EXISTS quality_category VARCHAR(20),
    ADD COLUMN IF NOT EXISTS meter_type VARCHAR(20),
    ADD COLUMN IF NOT EXISTS reading_source VARCHAR(30),
    -- serial-number check: match | mismatch | not_found | inconclusive
    ADD COLUMN IF NOT EXISTS meter_number_check VARCHAR(20),
    -- raw pipeline outputs (coarse/rescan/model candidates, reasons) for audit
    ADD COLUMN IF NOT EXISTS raw_output JSONB,
    -- reviewer correction; predicted_reading keeps the raw OCR value
    ADD COLUMN IF NOT EXISTS verified_reading VARCHAR(30),
    ADD COLUMN IF NOT EXISTS verified_by UUID REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS verified_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS image_id UUID REFERENCES meter_images(id) ON DELETE SET NULL;

-- ---------------------------------------------------------------------
-- Anomalies
-- ---------------------------------------------------------------------
ALTER TABLE anomalies
    ADD COLUMN IF NOT EXISTS details JSONB,
    ADD COLUMN IF NOT EXISTS resolved_by UUID REFERENCES users(id) ON DELETE SET NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_anomalies_reading_type
    ON anomalies(reading_id, anomaly_type);

-- ---------------------------------------------------------------------
-- Notifications
-- ---------------------------------------------------------------------
ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(200),
    ADD COLUMN IF NOT EXISTS entity_type VARCHAR(50),
    ADD COLUMN IF NOT EXISTS entity_id UUID;

CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_user_dedupe
    ON notifications(user_id, dedupe_key);

-- ---------------------------------------------------------------------
-- LCR: at most one open case per reading
-- ---------------------------------------------------------------------
CREATE UNIQUE INDEX IF NOT EXISTS uq_lcr_open_case_per_reading
    ON lcr_cases(reading_id)
    WHERE status IN ('pending', 'revisit_required');

-- ---------------------------------------------------------------------
-- Audit metadata
-- ---------------------------------------------------------------------
ALTER TABLE audit_logs
    ADD COLUMN IF NOT EXISTS metadata JSONB;

CREATE INDEX IF NOT EXISTS idx_audit_entity
    ON audit_logs(entity_type, entity_id);

COMMIT;
