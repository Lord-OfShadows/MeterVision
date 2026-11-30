-- =====================================================================
-- Integration tests for migrations 013-015 workflow functions.
--
-- Run against a THROWAWAY database that has all migrations + seed_data:
--   psql -v ON_ERROR_STOP=1 -d <test_db> -f tests/sql/test_workflow_functions.sql
-- Everything runs inside a transaction that is rolled back at the end.
-- Any failed assertion raises and aborts with a non-zero exit code.
-- NEVER run against production.
-- =====================================================================

BEGIN;

CREATE TEMP TABLE t_ctx (k TEXT PRIMARY KEY, v TEXT);

CREATE OR REPLACE FUNCTION pg_temp.assert(cond BOOLEAN, msg TEXT) RETURNS VOID
LANGUAGE plpgsql AS $$
BEGIN
    IF cond IS DISTINCT FROM TRUE THEN
        RAISE EXCEPTION 'ASSERTION FAILED: %', msg;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION pg_temp.expect_error(sql TEXT, prefix TEXT) RETURNS VOID
LANGUAGE plpgsql AS $$
BEGIN
    BEGIN
        EXECUTE sql;
    EXCEPTION WHEN OTHERS THEN
        IF position(prefix IN SQLERRM) = 1 THEN
            RETURN;
        END IF;
        RAISE EXCEPTION 'expected error starting with "%" but got "%"', prefix, SQLERRM;
    END;
    RAISE EXCEPTION 'expected error "%" but statement succeeded: %', prefix, sql;
END $$;

-- Fresh consumer with a known baseline, plus officer / reviewer from seed.
INSERT INTO consumers (id, consumer_number, account_number, consumer_name, address,
                       meter_number, meter_type, previous_reading, is_active)
VALUES ('aaaaaaaa-0000-4000-8000-000000000001', 'T-C-1', 'T-ACC-1', 'Test Consumer',
        'Test Address', 'T-MTR-1', 'digital', 1000.00, TRUE);

-- ---------------------------------------------------------------------
-- 1. Ingest: created / duplicate / conflict
-- ---------------------------------------------------------------------
DO $$
DECLARE r JSONB; r2 JSONB; r3 JSONB;
BEGIN
    r := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000001',
        'aaaaaaaa-0000-4000-8000-000000000001',
        '22222222-2222-4222-8222-222222222222',
        1100, NULL, NULL, '2026-01-10T10:00:00Z', 'dev-1', TRUE);
    PERFORM pg_temp.assert(r->>'result' = 'created', 'first ingest creates');
    PERFORM pg_temp.assert(r->>'sync_id' IS NOT NULL, 'sync row created');
    INSERT INTO t_ctx VALUES ('r1', r->>'reading_id');

    r2 := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000001',
        'aaaaaaaa-0000-4000-8000-000000000001',
        '22222222-2222-4222-8222-222222222222',
        1100, NULL, NULL, '2026-01-10T10:00:00Z', 'dev-1', TRUE);
    PERFORM pg_temp.assert(r2->>'result' = 'duplicate', 'retry is duplicate');
    PERFORM pg_temp.assert(r2->>'reading_id' = r->>'reading_id', 'duplicate returns same id');

    r3 := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000001',
        'aaaaaaaa-0000-4000-8000-000000000001',
        '22222222-2222-4222-8222-222222222222',
        1999, NULL, NULL, '2026-01-10T10:00:00Z', 'dev-1', TRUE);
    PERFORM pg_temp.assert(r3->>'result' = 'conflict', 'different payload is conflict');

    PERFORM pg_temp.assert(
        (SELECT COUNT(*) FROM meter_readings WHERE client_reading_id = 'bbbbbbbb-0000-4000-8000-000000000001') = 1,
        'exactly one reading stored');
    PERFORM pg_temp.assert(
        (SELECT reading_value FROM meter_readings WHERE id = (r->>'reading_id')::UUID) = 1100,
        'conflict did not overwrite');
    PERFORM pg_temp.assert(
        (SELECT units_consumed FROM meter_readings WHERE id = (r->>'reading_id')::UUID) = 100,
        'provisional units = 1100 - 1000');
END $$;

-- Archived consumer cannot receive readings
UPDATE consumers SET deleted_at = NOW() WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001';
SELECT pg_temp.expect_error(
    $q$SELECT mv_ingest_reading('bbbbbbbb-0000-4000-8000-0000000000ff',
        'aaaaaaaa-0000-4000-8000-000000000001','22222222-2222-4222-8222-222222222222',
        1, NULL, NULL, NOW(), NULL, FALSE)$q$, 'MV_NOT_FOUND');
UPDATE consumers SET deleted_at = NULL WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001';

-- ---------------------------------------------------------------------
-- 2. Approve: baseline moves, idempotent, conflict on different correction
-- ---------------------------------------------------------------------
DO $$
DECLARE rid UUID := (SELECT v FROM t_ctx WHERE k = 'r1')::UUID; a JSONB; b JSONB;
BEGIN
    a := mv_approve_reading(rid, '11111111-1111-4111-8111-111111111111', 'ok', NULL);
    PERFORM pg_temp.assert((a->>'already_approved')::BOOLEAN = FALSE, 'first approval');
    PERFORM pg_temp.assert((a->>'baseline_moved')::BOOLEAN, 'baseline moved');
    PERFORM pg_temp.assert(
        (SELECT previous_reading FROM consumers WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001') = 1100,
        'consumer baseline is now 1100');
    PERFORM pg_temp.assert(
        (SELECT reviewed_by FROM meter_readings WHERE id = rid) = '11111111-1111-4111-8111-111111111111',
        'reviewer recorded');

    b := mv_approve_reading(rid, '11111111-1111-4111-8111-111111111111', 'again', NULL);
    PERFORM pg_temp.assert((b->>'already_approved')::BOOLEAN, 'second approval is a no-op');
    PERFORM pg_temp.assert(
        (SELECT COUNT(*) FROM audit_logs WHERE entity_id = rid AND action = 'approve') = 1,
        'only one approve audit row');
END $$;

SELECT pg_temp.expect_error(
    format('SELECT mv_approve_reading(%L, %L, NULL, 1234)',
           (SELECT v FROM t_ctx WHERE k = 'r1'), '11111111-1111-4111-8111-111111111111'),
    'MV_CONFLICT');

SELECT pg_temp.expect_error(
    format('SELECT mv_reject_reading(%L, %L, NULL)',
           (SELECT v FROM t_ctx WHERE k = 'r1'), '11111111-1111-4111-8111-111111111111'),
    'MV_CONFLICT');

-- ---------------------------------------------------------------------
-- 3. Out-of-order approval does not move the baseline backwards
-- ---------------------------------------------------------------------
DO $$
DECLARE newer JSONB; older JSONB; a JSONB; b JSONB;
BEGIN
    newer := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000003',
        'aaaaaaaa-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222',
        1300, NULL, NULL, '2026-03-10T10:00:00Z', NULL, FALSE);
    older := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000002',
        'aaaaaaaa-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222',
        1200, NULL, NULL, '2026-02-10T10:00:00Z', NULL, FALSE);

    a := mv_approve_reading((newer->>'reading_id')::UUID, '11111111-1111-4111-8111-111111111111', NULL, NULL);
    PERFORM pg_temp.assert((a->>'units_consumed')::NUMERIC = 200, 'newer: 1300 - 1100');

    b := mv_approve_reading((older->>'reading_id')::UUID, '11111111-1111-4111-8111-111111111111', NULL, NULL);
    PERFORM pg_temp.assert((b->>'baseline_moved')::BOOLEAN = FALSE, 'older approval keeps newer baseline');
    PERFORM pg_temp.assert((b->>'units_consumed')::NUMERIC = 100, 'older: 1200 - 1100');
    PERFORM pg_temp.assert(
        (SELECT previous_reading FROM consumers WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001') = 1300,
        'baseline still 1300');
    PERFORM pg_temp.assert(
        (SELECT units_consumed FROM meter_readings WHERE id = (newer->>'reading_id')::UUID) = 100,
        'newer reading rechained: 1300 - 1200');
END $$;

-- Lower than previous approved -> refused
DO $$
DECLARE low JSONB;
BEGIN
    low := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000004',
        'aaaaaaaa-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222',
        900, NULL, NULL, '2026-04-10T10:00:00Z', NULL, FALSE);
    INSERT INTO t_ctx VALUES ('low', low->>'reading_id');
    PERFORM pg_temp.assert(
        (SELECT units_consumed FROM meter_readings WHERE id = (low->>'reading_id')::UUID) IS NULL,
        'negative provisional consumption stored as NULL');
END $$;
SELECT pg_temp.expect_error(
    format('SELECT mv_approve_reading(%L, %L, NULL, NULL)',
           (SELECT v FROM t_ctx WHERE k = 'low'), '11111111-1111-4111-8111-111111111111'),
    'MV_CONFLICT');

-- ---------------------------------------------------------------------
-- 4. LCR: correction applied, anomaly resolved, repeat is a no-op,
--    other reviewer forbidden, conflicting decision refused
-- ---------------------------------------------------------------------
DO $$
DECLARE rid UUID := (SELECT v FROM t_ctx WHERE k = 'low')::UUID; cid UUID; aid UUID; d JSONB; d2 JSONB;
BEGIN
    INSERT INTO anomalies (reading_id, anomaly_type, reason, severity, status, detected_by)
    VALUES (rid, 'negative_consumption', 'test', 'high', 'pending', 'system') RETURNING id INTO aid;
    UPDATE meter_readings SET reading_status = 'review' WHERE id = rid;
    INSERT INTO lcr_cases (anomaly_id, reading_id, assigned_to, status)
    VALUES (aid, rid, '33333333-3333-4333-8333-333333333333', 'pending') RETURNING id INTO cid;
    INSERT INTO t_ctx VALUES ('case', cid::TEXT);

    -- another LCR user may not decide it
    INSERT INTO users (id, name, email, password_hash, role, is_active)
    VALUES ('cccccccc-0000-4000-8000-000000000001', 'Other LCR', 'other.lcr@test', 'x', 'lcr', TRUE);
    BEGIN
        PERFORM mv_lcr_decide(cid, 'cccccccc-0000-4000-8000-000000000001', 'lcr', 'approved', 1400, 'x');
        RAISE EXCEPTION 'expected forbidden';
    EXCEPTION WHEN OTHERS THEN
        PERFORM pg_temp.assert(position('MV_FORBIDDEN' IN SQLERRM) = 1, 'other reviewer forbidden: ' || SQLERRM);
    END;

    -- revisit keeps the case open
    d := mv_lcr_decide(cid, '33333333-3333-4333-8333-333333333333', 'lcr', 'revisit_required', NULL, 'go again');
    PERFORM pg_temp.assert((SELECT status FROM lcr_cases WHERE id = cid) = 'revisit_required', 'revisit stored');

    d := mv_lcr_decide(cid, '33333333-3333-4333-8333-333333333333', 'lcr', 'approved', 1400, 'meter shows 1400');
    PERFORM pg_temp.assert((SELECT reading_status FROM meter_readings WHERE id = rid) = 'completed', 'reading approved');
    PERFORM pg_temp.assert((SELECT reading_value FROM meter_readings WHERE id = rid) = 1400, 'corrected value applied');
    PERFORM pg_temp.assert((SELECT original_reading_value FROM meter_readings WHERE id = rid) = 900, 'original kept');
    PERFORM pg_temp.assert((SELECT units_consumed FROM meter_readings WHERE id = rid) = 100, '1400 - 1300');
    PERFORM pg_temp.assert((SELECT status FROM anomalies WHERE id = aid) = 'resolved', 'anomaly resolved');
    PERFORM pg_temp.assert((SELECT corrected_reading FROM lcr_cases WHERE id = cid) = 1400, 'case stores correction');
    PERFORM pg_temp.assert(
        (SELECT previous_reading FROM consumers WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001') = 1400,
        'baseline advanced to corrected value');

    d2 := mv_lcr_decide(cid, '33333333-3333-4333-8333-333333333333', 'lcr', 'approved', 1400, 'dup');
    PERFORM pg_temp.assert((d2->>'already_decided')::BOOLEAN, 'repeat decision is a no-op');
END $$;

SELECT pg_temp.expect_error(
    format('SELECT mv_lcr_decide(%L, %L, %L, %L, NULL, NULL)',
           (SELECT v FROM t_ctx WHERE k = 'case'), '33333333-3333-4333-8333-333333333333', 'lcr', 'rejected'),
    'MV_CONFLICT');

-- Corrected value only allowed with approval
SELECT pg_temp.expect_error(
    format('SELECT mv_lcr_decide(%L, %L, %L, %L, 5, NULL)',
           (SELECT v FROM t_ctx WHERE k = 'case'), '11111111-1111-4111-8111-111111111111', 'admin', 'rejected'),
    'MV_INVALID');

-- ---------------------------------------------------------------------
-- 5. History protection
-- ---------------------------------------------------------------------
SELECT pg_temp.expect_error(
    $q$DELETE FROM consumers WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001'$q$,
    'update or delete on table "consumers" violates foreign key constraint');
SELECT pg_temp.expect_error(
    $q$DELETE FROM users WHERE id = '22222222-2222-4222-8222-222222222222'$q$,
    'update or delete on table "users" violates foreign key constraint');

-- Anomaly de-duplication constraint
SELECT pg_temp.expect_error(
    format($q$INSERT INTO anomalies (reading_id, anomaly_type, severity) VALUES (%L, 'negative_consumption', 'high')$q$,
           (SELECT v FROM t_ctx WHERE k = 'low')),
    'duplicate key value violates unique constraint');

-- One open LCR case per reading
DO $$
DECLARE rid UUID := (SELECT v FROM t_ctx WHERE k = 'r1')::UUID;
BEGIN
    INSERT INTO lcr_cases (reading_id, status) VALUES (rid, 'pending');
    BEGIN
        INSERT INTO lcr_cases (reading_id, status) VALUES (rid, 'pending');
        RAISE EXCEPTION 'expected unique violation';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
END $$;

-- ---------------------------------------------------------------------
-- 6. Direct approval / rejection settles open anomalies and LCR cases
-- ---------------------------------------------------------------------
DO $$
DECLARE a JSONB; b JSONB; cid UUID; aid UUID;
BEGIN
    a := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000006',
        'aaaaaaaa-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222',
        1500, NULL, NULL, '2026-05-10T10:00:00Z', NULL, FALSE);
    INSERT INTO anomalies (reading_id, anomaly_type, severity, status)
    VALUES ((a->>'reading_id')::UUID, 'high_consumption', 'medium', 'pending') RETURNING id INTO aid;
    INSERT INTO lcr_cases (reading_id, anomaly_id, status)
    VALUES ((a->>'reading_id')::UUID, aid, 'pending') RETURNING id INTO cid;

    PERFORM mv_approve_reading((a->>'reading_id')::UUID, '11111111-1111-4111-8111-111111111111', 'direct', NULL);
    PERFORM pg_temp.assert((SELECT status FROM anomalies WHERE id = aid) = 'resolved', 'approve resolves anomaly');
    PERFORM pg_temp.assert((SELECT status FROM lcr_cases WHERE id = cid) = 'approved', 'approve closes case');

    b := mv_ingest_reading('bbbbbbbb-0000-4000-8000-000000000007',
        'aaaaaaaa-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222',
        1600, NULL, NULL, '2026-06-10T10:00:00Z', NULL, FALSE);
    INSERT INTO lcr_cases (reading_id, status) VALUES ((b->>'reading_id')::UUID, 'revisit_required') RETURNING id INTO cid;
    PERFORM mv_reject_reading((b->>'reading_id')::UUID, '11111111-1111-4111-8111-111111111111', 'bad photo');
    PERFORM pg_temp.assert((SELECT status FROM lcr_cases WHERE id = cid) = 'rejected', 'reject closes case');
    PERFORM pg_temp.assert(
        (SELECT previous_reading FROM consumers WHERE id = 'aaaaaaaa-0000-4000-8000-000000000001') = 1500,
        'rejection does not move baseline');
END $$;

SELECT 'ALL WORKFLOW FUNCTION TESTS PASSED' AS result;

ROLLBACK;
