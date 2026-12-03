-- =====================================================================
-- 017_reading_ai_feedback.sql
--
-- Stores what the on-device-triggered AI suggestion (POST /api/v1/ml/read-meter)
-- proposed for a reading and what the officer did with it, so real-world
-- model performance can be measured against the officer's reading.
--
-- Design decisions
--   * SEPARATE TABLE, not new columns on meter_readings. Nothing that computes
--     units, anomalies, LCR cases, approvals or dashboard figures reads this
--     table; meter_readings.reading_value stays the only authoritative value
--     (and original_reading_value keeps the officer's value after a reviewer
--     correction). No mv_* function references this table.
--   * mv_ingest_reading is NOT changed. Its signature is referenced by name in
--     015 (REVOKE/GRANT by exact signature), by app/services/workflow_service.py
--     and by tests/sql; changing it would need DROP + recreate + re-grant and
--     would put the submission path at risk for metadata that does not need to
--     be atomic with the reading. Feedback is written by a separate function
--     right after ingestion, and a failure there never affects the reading.
--   * One row per reading, FIRST WRITE WINS (offline retries replay the same
--     payload; later replays are ignored).
--   * Only the officer who submitted the reading can attach feedback.
--   * No personal data and no image: reading id, decision, suggested digits,
--     reason codes, uncalibrated model signals, model version, timestamp.
--   * Backward compatible: older app builds send no feedback, so no row is
--     written; the API field is optional.
--
-- Rollback (no other object depends on these):
--   DROP FUNCTION IF EXISTS mv_record_ai_feedback(UUID, UUID, TEXT, TEXT, TEXT,
--       TEXT, TEXT, TEXT[], NUMERIC, NUMERIC, NUMERIC);
--   DROP TABLE IF EXISTS reading_ai_feedback;
-- =====================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS reading_ai_feedback (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reading_id UUID NOT NULL UNIQUE
        REFERENCES meter_readings(id)
        ON DELETE CASCADE,

    -- What the officer did with the suggestion.
    --   accepted     used the suggestion unchanged
    --   edited       started from the suggestion and changed it
    --   rejected     dismissed the suggestion and typed the reading
    --   not_offered  the model returned no suggestion (decision = manual)
    --   unavailable  no AI result: offline, timeout, error, model down
    outcome VARCHAR(20) NOT NULL
        CHECK (outcome IN ('accepted', 'edited', 'rejected', 'not_offered', 'unavailable')),

    -- The model's decision (NULL when no AI result was obtained).
    decision VARCHAR(30)
        CHECK (decision IN ('auto_suggest', 'needs_confirmation', 'manual')),

    -- Digits suggested by the model, no leading zeros. A STRING on purpose,
    -- like ocr_results.predicted_reading.
    suggested_reading VARCHAR(30)
        CHECK (suggested_reading ~ '^[0-9]{1,30}$'),

    display_type VARCHAR(20)
        CHECK (display_type IN ('lit_lcd', 'unlit_lcd', 'drum', 'unknown')),

    -- Machine reason codes from the model response, e.g. drum_counter_not_supported.
    reasons TEXT[]
        CHECK (reasons IS NULL OR cardinality(reasons) <= 20),

    -- Uncalibrated model signals, kept so thresholds can be calibrated later.
    detector_confidence NUMERIC(5,4) CHECK (detector_confidence BETWEEN 0 AND 1),
    reader_confidence   NUMERIC(5,4) CHECK (reader_confidence   BETWEEN 0 AND 1),
    variant_agreement   NUMERIC(5,4) CHECK (variant_agreement   BETWEEN 0 AND 1),

    model_version VARCHAR(80),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- A suggestion was shown => outcome is about it; none shown => no digits.
    CONSTRAINT ai_feedback_outcome_consistent CHECK (
        (outcome IN ('accepted', 'edited', 'rejected')
            AND suggested_reading IS NOT NULL
            AND decision IN ('auto_suggest', 'needs_confirmation'))
        OR
        (outcome IN ('not_offered', 'unavailable') AND suggested_reading IS NULL)
    ),
    CONSTRAINT ai_feedback_not_offered_has_decision CHECK (
        outcome <> 'not_offered' OR decision = 'manual'
    )
);

CREATE INDEX IF NOT EXISTS idx_ai_feedback_outcome ON reading_ai_feedback(outcome);
CREATE INDEX IF NOT EXISTS idx_ai_feedback_model ON reading_ai_feedback(model_version);

-- Same policy as 016: backend-only access via the service role.
ALTER TABLE reading_ai_feedback ENABLE ROW LEVEL SECURITY;


-- ---------------------------------------------------------------------
-- Record feedback for a reading. Never raises for "normal" situations:
--   recorded  row inserted
--   exists    a row already exists for this reading (first write wins)
--   skipped   reading not found, or it belongs to another officer
-- Invalid values still raise via the CHECK constraints; the backend
-- validates first and treats any error here as non-fatal.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION mv_record_ai_feedback(
    p_reading_id UUID,
    p_officer_id UUID,
    p_outcome TEXT,
    p_decision TEXT,
    p_suggested_reading TEXT,
    p_model_version TEXT,
    p_display_type TEXT,
    p_reasons TEXT[],
    p_detector_confidence NUMERIC,
    p_reader_confidence NUMERIC,
    p_variant_agreement NUMERIC
) RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
    v_officer UUID;
    v_id UUID;
BEGIN
    SELECT officer_id INTO v_officer FROM meter_readings WHERE id = p_reading_id;
    IF NOT FOUND OR v_officer IS DISTINCT FROM p_officer_id THEN
        RETURN jsonb_build_object('result', 'skipped');
    END IF;

    INSERT INTO reading_ai_feedback (
        reading_id, outcome, decision, suggested_reading, display_type, reasons,
        detector_confidence, reader_confidence, variant_agreement, model_version
    ) VALUES (
        p_reading_id, p_outcome, p_decision, p_suggested_reading, p_display_type, p_reasons,
        p_detector_confidence, p_reader_confidence, p_variant_agreement, p_model_version
    )
    ON CONFLICT (reading_id) DO NOTHING
    RETURNING id INTO v_id;

    IF v_id IS NULL THEN
        RETURN jsonb_build_object('result', 'exists');
    END IF;
    RETURN jsonb_build_object('result', 'recorded', 'id', v_id);
END;
$$;

-- Same lock-down as 015: service role only.
REVOKE ALL ON FUNCTION mv_record_ai_feedback(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT[], NUMERIC, NUMERIC, NUMERIC) FROM PUBLIC;
DO $$
DECLARE
    fn TEXT := 'mv_record_ai_feedback(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT[], NUMERIC, NUMERIC, NUMERIC)';
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon', fn);
        EXECUTE 'REVOKE ALL ON TABLE reading_ai_feedback FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated', fn);
        EXECUTE 'REVOKE ALL ON TABLE reading_ai_feedback FROM authenticated';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO service_role', fn);
    END IF;
END
$$;

COMMIT;
