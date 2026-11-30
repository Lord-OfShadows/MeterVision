-- =====================================================================
-- 015_workflow_functions.sql
--
-- Transactional workflow functions called by the FastAPI backend through
-- Supabase RPC (supabase.rpc(...)). Each call runs in ONE transaction, so
-- the reading, consumer baseline, anomalies, LCR case and audit row are
-- updated together or not at all. Separate PostgREST calls cannot give
-- that guarantee.
--
-- Error convention: RAISE EXCEPTION with a message prefixed by
--   MV_NOT_FOUND:  -> HTTP 404
--   MV_CONFLICT:   -> HTTP 409
--   MV_INVALID:    -> HTTP 422
--   MV_FORBIDDEN:  -> HTTP 403
-- (mapped in app/core/db_errors.py)
--
-- Security: EXECUTE is revoked from PUBLIC/anon/authenticated so the
-- functions can only be called with the service-role key (the backend).
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- Audit helper
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION mv_audit(
    p_actor UUID,
    p_action TEXT,
    p_entity_type TEXT,
    p_entity_id UUID,
    p_description TEXT,
    p_metadata JSONB DEFAULT NULL
) RETURNS VOID
LANGUAGE sql
AS $$
    INSERT INTO audit_logs (user_id, action, entity_type, entity_id, description, metadata)
    VALUES (p_actor, p_action, p_entity_type, p_entity_id, p_description, p_metadata);
$$;


-- ---------------------------------------------------------------------
-- Idempotent reading ingest (online submit and offline sync)
--
-- Returns {result: created|duplicate|conflict, reading_id, sync_id, ...}
--   created   - new reading inserted
--   duplicate - same client_reading_id with an identical payload already
--               exists; nothing is changed and the existing ids returned
--   conflict  - same client_reading_id but a DIFFERENT payload; nothing is
--               changed (the server copy is never overwritten)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION mv_ingest_reading(
    p_client_reading_id UUID,
    p_consumer_id UUID,
    p_officer_id UUID,
    p_reading_value NUMERIC,
    p_latitude NUMERIC,
    p_longitude NUMERIC,
    p_captured_at TIMESTAMPTZ,
    p_device_id TEXT DEFAULT NULL,
    p_track_sync BOOLEAN DEFAULT FALSE
) RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
    v_consumer consumers%ROWTYPE;
    v_existing meter_readings%ROWTYPE;
    v_reading_id UUID;
    v_prev NUMERIC;
    v_units NUMERIC;
    v_sync_id UUID;
BEGIN
    IF p_client_reading_id IS NULL THEN
        RAISE EXCEPTION 'MV_INVALID: client_reading_id is required';
    END IF;
    IF p_reading_value IS NULL OR p_reading_value < 0 THEN
        RAISE EXCEPTION 'MV_INVALID: reading_value must be a non-negative number';
    END IF;

    SELECT * INTO v_consumer FROM consumers WHERE id = p_consumer_id;
    IF NOT FOUND OR v_consumer.deleted_at IS NOT NULL OR NOT COALESCE(v_consumer.is_active, FALSE) THEN
        RAISE EXCEPTION 'MV_NOT_FOUND: consumer not found or archived';
    END IF;

    v_prev := v_consumer.previous_reading;
    -- Provisional consumption; recomputed on approval. A negative value is
    -- stored as NULL here and flagged by anomaly detection.
    IF v_prev IS NOT NULL AND p_reading_value >= v_prev THEN
        v_units := p_reading_value - v_prev;
    END IF;

    INSERT INTO meter_readings (
        client_reading_id, consumer_id, officer_id, reading_value,
        previous_reading, units_consumed, latitude, longitude,
        reading_status, captured_at
    ) VALUES (
        p_client_reading_id, p_consumer_id, p_officer_id, p_reading_value,
        v_prev, v_units, p_latitude, p_longitude,
        'pending', p_captured_at
    )
    ON CONFLICT (client_reading_id) DO NOTHING
    RETURNING id INTO v_reading_id;

    IF v_reading_id IS NULL THEN
        -- Already ingested: compare the logical payload.
        SELECT * INTO v_existing
        FROM meter_readings
        WHERE client_reading_id = p_client_reading_id;

        SELECT id INTO v_sync_id FROM sync_queue WHERE reading_id = v_existing.id;

        IF v_existing.consumer_id = p_consumer_id
           AND v_existing.officer_id = p_officer_id
           AND COALESCE(v_existing.original_reading_value, v_existing.reading_value) = ROUND(p_reading_value, 2)
           AND v_existing.captured_at IS NOT DISTINCT FROM p_captured_at
        THEN
            RETURN jsonb_build_object(
                'result', 'duplicate',
                'reading_id', v_existing.id,
                'sync_id', v_sync_id,
                'reading_status', v_existing.reading_status
            );
        END IF;

        RETURN jsonb_build_object(
            'result', 'conflict',
            'reading_id', v_existing.id,
            'sync_id', v_sync_id,
            'reading_status', v_existing.reading_status
        );
    END IF;

    IF p_track_sync THEN
        INSERT INTO sync_queue (
            reading_id, client_reading_id, device_id, sync_status,
            retry_count, last_attempt
        ) VALUES (
            v_reading_id, p_client_reading_id, p_device_id, 'pending',
            0, NOW()
        )
        ON CONFLICT (reading_id) DO NOTHING
        RETURNING id INTO v_sync_id;
    END IF;

    PERFORM mv_audit(
        p_officer_id, 'create', 'meter_reading', v_reading_id,
        CASE WHEN p_track_sync THEN 'Reading received via offline sync'
             ELSE 'Reading submitted' END,
        jsonb_build_object('client_reading_id', p_client_reading_id,
                           'device_id', p_device_id)
    );

    RETURN jsonb_build_object(
        'result', 'created',
        'reading_id', v_reading_id,
        'sync_id', v_sync_id,
        'reading_status', 'pending'
    );
END;
$$;


-- ---------------------------------------------------------------------
-- Approve a reading and move the consumer baseline.
--
-- * Idempotent: approving an already-approved reading with no (or the
--   same) correction returns already_approved=true and changes nothing.
-- * Consumption is computed against the latest APPROVED reading captured
--   before this one (falls back to the snapshot taken at submission).
-- * The consumer baseline only moves forward in capture time, so
--   approving an older reading never overwrites a newer baseline.
-- * Readings lower than the previous approved reading are refused: the
--   schema has no meter-replacement / rollover model, so those need an
--   explicit correction.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION mv_approve_reading(
    p_reading_id UUID,
    p_actor UUID,
    p_remarks TEXT DEFAULT NULL,
    p_corrected_value NUMERIC DEFAULT NULL
) RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
    r meter_readings%ROWTYPE;
    c consumers%ROWTYPE;
    v_value NUMERIC;
    v_prev NUMERIC;
    v_units NUMERIC;
    v_captured TIMESTAMPTZ;
    v_next RECORD;
    v_baseline_moved BOOLEAN := FALSE;
BEGIN
    SELECT * INTO r FROM meter_readings WHERE id = p_reading_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'MV_NOT_FOUND: reading not found';
    END IF;

    IF p_corrected_value IS NOT NULL THEN
        p_corrected_value := ROUND(p_corrected_value, 2);
    END IF;

    IF r.reading_status = 'completed' THEN
        IF p_corrected_value IS NOT NULL AND p_corrected_value <> r.reading_value THEN
            RAISE EXCEPTION 'MV_CONFLICT: reading is already approved with value %', r.reading_value;
        END IF;
        RETURN jsonb_build_object(
            'reading_id', r.id,
            'already_approved', TRUE,
            'reading_value', r.reading_value,
            'units_consumed', r.units_consumed,
            'baseline_moved', FALSE
        );
    END IF;

    IF r.reading_status = 'rejected' THEN
        RAISE EXCEPTION 'MV_CONFLICT: a rejected reading cannot be approved';
    END IF;

    v_value := COALESCE(p_corrected_value, r.reading_value);
    IF v_value IS NULL OR v_value < 0 THEN
        RAISE EXCEPTION 'MV_INVALID: reading value must be a non-negative number';
    END IF;

    -- Lock the consumer row: serialises concurrent approvals per consumer.
    SELECT * INTO c FROM consumers WHERE id = r.consumer_id FOR UPDATE;

    v_captured := COALESCE(r.captured_at, r.created_at);

    SELECT mr.reading_value INTO v_prev
    FROM meter_readings mr
    WHERE mr.consumer_id = r.consumer_id
      AND mr.reading_status = 'completed'
      AND mr.id <> r.id
      AND COALESCE(mr.captured_at, mr.created_at) < v_captured
    ORDER BY COALESCE(mr.captured_at, mr.created_at) DESC
    LIMIT 1;

    IF v_prev IS NULL THEN
        v_prev := r.previous_reading;
    END IF;

    IF v_prev IS NOT NULL AND v_value < v_prev THEN
        RAISE EXCEPTION
            'MV_CONFLICT: reading % is lower than the previous approved reading %; correct the value (meter replacement/rollover is not supported)',
            v_value, v_prev;
    END IF;

    -- A LATER approved reading must not be lower than this one.
    SELECT mr.id, mr.reading_value INTO v_next
    FROM meter_readings mr
    WHERE mr.consumer_id = r.consumer_id
      AND mr.reading_status = 'completed'
      AND mr.id <> r.id
      AND COALESCE(mr.captured_at, mr.created_at) > v_captured
    ORDER BY COALESCE(mr.captured_at, mr.created_at) ASC
    LIMIT 1;

    IF v_next.id IS NOT NULL AND v_next.reading_value < v_value THEN
        RAISE EXCEPTION
            'MV_CONFLICT: a later approved reading (%) is lower than %',
            v_next.reading_value, v_value;
    END IF;

    v_units := CASE WHEN v_prev IS NULL THEN NULL ELSE v_value - v_prev END;

    UPDATE meter_readings
    SET reading_status = 'completed',
        original_reading_value = CASE
            WHEN p_corrected_value IS NOT NULL AND p_corrected_value <> r.reading_value
                THEN COALESCE(r.original_reading_value, r.reading_value)
            ELSE r.original_reading_value
        END,
        reading_value = v_value,
        previous_reading = v_prev,
        units_consumed = v_units,
        reviewed_by = p_actor,
        reviewed_at = NOW(),
        review_remarks = p_remarks,
        updated_at = NOW()
    WHERE id = r.id;

    -- Keep the chain consistent when approving out of order.
    IF v_next.id IS NOT NULL THEN
        UPDATE meter_readings
        SET previous_reading = v_value,
            units_consumed = v_next.reading_value - v_value,
            updated_at = NOW()
        WHERE id = v_next.id;
    END IF;

    -- The decision settles any open anomalies and LCR case on the reading.
    UPDATE anomalies
    SET status = 'resolved', resolved_at = NOW(), resolved_by = p_actor
    WHERE reading_id = r.id AND status = 'pending';

    UPDATE lcr_cases
    SET status = 'approved',
        reviewed_at = NOW(),
        reviewed_by = p_actor,
        remarks = COALESCE(remarks, 'Closed: reading approved')
    WHERE reading_id = r.id AND status IN ('pending', 'revisit_required');

    IF c.baseline_captured_at IS NULL OR v_captured >= c.baseline_captured_at THEN
        UPDATE consumers
        SET previous_reading = v_value,
            baseline_reading_id = r.id,
            baseline_captured_at = v_captured,
            updated_at = NOW()
        WHERE id = c.id;
        v_baseline_moved := TRUE;
    END IF;

    PERFORM mv_audit(
        p_actor, 'approve', 'meter_reading', r.id,
        'Reading approved',
        jsonb_build_object(
            'reading_value', v_value,
            'original_value', r.reading_value,
            'corrected', p_corrected_value IS NOT NULL AND p_corrected_value <> r.reading_value,
            'previous_reading', v_prev,
            'units_consumed', v_units,
            'baseline_moved', v_baseline_moved,
            'remarks', p_remarks
        )
    );

    RETURN jsonb_build_object(
        'reading_id', r.id,
        'already_approved', FALSE,
        'reading_value', v_value,
        'previous_reading', v_prev,
        'units_consumed', v_units,
        'baseline_moved', v_baseline_moved
    );
END;
$$;


-- ---------------------------------------------------------------------
-- Reject a reading. Idempotent; an approved reading cannot be rejected.
-- Open anomalies on the reading are resolved (handled by the rejection).
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION mv_reject_reading(
    p_reading_id UUID,
    p_actor UUID,
    p_remarks TEXT DEFAULT NULL
) RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
    r meter_readings%ROWTYPE;
BEGIN
    SELECT * INTO r FROM meter_readings WHERE id = p_reading_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'MV_NOT_FOUND: reading not found';
    END IF;

    IF r.reading_status = 'rejected' THEN
        RETURN jsonb_build_object('reading_id', r.id, 'already_rejected', TRUE);
    END IF;
    IF r.reading_status = 'completed' THEN
        RAISE EXCEPTION 'MV_CONFLICT: an approved reading cannot be rejected';
    END IF;

    UPDATE meter_readings
    SET reading_status = 'rejected',
        reviewed_by = p_actor,
        reviewed_at = NOW(),
        review_remarks = p_remarks,
        updated_at = NOW()
    WHERE id = r.id;

    UPDATE anomalies
    SET status = 'resolved', resolved_at = NOW(), resolved_by = p_actor
    WHERE reading_id = r.id AND status = 'pending';

    UPDATE lcr_cases
    SET status = 'rejected',
        reviewed_at = NOW(),
        reviewed_by = p_actor,
        remarks = COALESCE(remarks, 'Closed: reading rejected')
    WHERE reading_id = r.id AND status IN ('pending', 'revisit_required');

    PERFORM mv_audit(
        p_actor, 'reject', 'meter_reading', r.id, 'Reading rejected',
        jsonb_build_object('remarks', p_remarks)
    );

    RETURN jsonb_build_object('reading_id', r.id, 'already_rejected', FALSE);
END;
$$;


-- ---------------------------------------------------------------------
-- LCR decision: approved | rejected | revisit_required
--
-- approved         -> reading approved (optionally with corrected value),
--                     baseline moved, anomalies resolved
-- rejected         -> reading rejected, anomalies resolved
-- revisit_required -> case stays open, reading set to 'review'
--
-- Repeating the same final decision is a no-op; a different decision on
-- a closed case is a conflict. LCR users may only decide cases assigned
-- to them (or unassigned cases, which they then take).
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION mv_lcr_decide(
    p_case_id UUID,
    p_actor UUID,
    p_actor_role TEXT,
    p_decision TEXT,
    p_corrected_value NUMERIC DEFAULT NULL,
    p_remarks TEXT DEFAULT NULL
) RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
    k lcr_cases%ROWTYPE;
    v_result JSONB := '{}'::JSONB;
BEGIN
    IF p_decision NOT IN ('approved', 'rejected', 'revisit_required') THEN
        RAISE EXCEPTION 'MV_INVALID: unknown decision %', p_decision;
    END IF;
    IF p_corrected_value IS NOT NULL AND p_decision <> 'approved' THEN
        RAISE EXCEPTION 'MV_INVALID: a corrected reading is only allowed when approving';
    END IF;
    IF p_corrected_value IS NOT NULL AND p_corrected_value < 0 THEN
        RAISE EXCEPTION 'MV_INVALID: corrected reading must be non-negative';
    END IF;

    SELECT * INTO k FROM lcr_cases WHERE id = p_case_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'MV_NOT_FOUND: LCR case not found';
    END IF;

    IF p_actor_role = 'lcr' AND k.assigned_to IS NOT NULL AND k.assigned_to <> p_actor THEN
        RAISE EXCEPTION 'MV_FORBIDDEN: this case is assigned to another reviewer';
    END IF;

    IF k.status IN ('approved', 'rejected') THEN
        IF k.status = p_decision
           AND (p_corrected_value IS NULL OR p_corrected_value = k.corrected_reading) THEN
            RETURN jsonb_build_object(
                'case_id', k.id, 'reading_id', k.reading_id,
                'status', k.status, 'already_decided', TRUE
            );
        END IF;
        RAISE EXCEPTION 'MV_CONFLICT: case is already %', k.status;
    END IF;

    IF p_decision = 'approved' THEN
        -- also resolves anomalies and closes the case row (updated below)
        v_result := mv_approve_reading(k.reading_id, p_actor, p_remarks, p_corrected_value);
    ELSIF p_decision = 'rejected' THEN
        v_result := mv_reject_reading(k.reading_id, p_actor, p_remarks);
    ELSE
        UPDATE meter_readings
        SET reading_status = 'review', updated_at = NOW()
        WHERE id = k.reading_id AND reading_status IN ('pending', 'review');
    END IF;

    UPDATE lcr_cases
    SET status = p_decision,
        corrected_reading = CASE WHEN p_decision = 'approved' THEN p_corrected_value ELSE corrected_reading END,
        remarks = p_remarks,
        reviewed_at = NOW(),
        reviewed_by = p_actor,
        assigned_to = COALESCE(assigned_to, CASE WHEN p_actor_role = 'lcr' THEN p_actor END)
    WHERE id = k.id;

    PERFORM mv_audit(
        p_actor,
        CASE p_decision WHEN 'approved' THEN 'approve' WHEN 'rejected' THEN 'reject' ELSE 'update' END,
        'lcr_case', k.id,
        'LCR decision: ' || p_decision,
        jsonb_build_object(
            'reading_id', k.reading_id,
            'corrected_reading', p_corrected_value,
            'remarks', p_remarks
        )
    );

    RETURN jsonb_build_object(
        'case_id', k.id,
        'reading_id', k.reading_id,
        'status', p_decision,
        'already_decided', FALSE,
        'reading', v_result
    );
END;
$$;


-- ---------------------------------------------------------------------
-- Lock down execution to the service role.
-- ---------------------------------------------------------------------
REVOKE ALL ON FUNCTION mv_audit(UUID, TEXT, TEXT, UUID, TEXT, JSONB) FROM PUBLIC;
REVOKE ALL ON FUNCTION mv_ingest_reading(UUID, UUID, UUID, NUMERIC, NUMERIC, NUMERIC, TIMESTAMPTZ, TEXT, BOOLEAN) FROM PUBLIC;
REVOKE ALL ON FUNCTION mv_approve_reading(UUID, UUID, TEXT, NUMERIC) FROM PUBLIC;
REVOKE ALL ON FUNCTION mv_reject_reading(UUID, UUID, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION mv_lcr_decide(UUID, UUID, TEXT, TEXT, NUMERIC, TEXT) FROM PUBLIC;

DO $$
DECLARE
    fn TEXT;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        'mv_audit(UUID, TEXT, TEXT, UUID, TEXT, JSONB)',
        'mv_ingest_reading(UUID, UUID, UUID, NUMERIC, NUMERIC, NUMERIC, TIMESTAMPTZ, TEXT, BOOLEAN)',
        'mv_approve_reading(UUID, UUID, TEXT, NUMERIC)',
        'mv_reject_reading(UUID, UUID, TEXT)',
        'mv_lcr_decide(UUID, UUID, TEXT, TEXT, NUMERIC, TEXT)'
    ] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon', fn);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated', fn);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO service_role', fn);
        END IF;
    END LOOP;
END
$$;

COMMIT;
