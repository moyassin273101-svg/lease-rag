-- 0018 — the purge aggregates failed logins into the audit log (finding F-51) before deleting
-- them. Design: docs/design/phase3b-plan.md section 8.6. Run every 5 minutes by the worker.
--
-- Failure rows are deleted only for completed 15-minute windows that ended at least 15 minutes
-- ago (cutoff: start of the current window minus 15 minutes, so every deleted row is older than
-- 15 minutes, which the maintenance policy of 0006 also requires). All rows of a window are
-- aggregated and deleted by the same run: one audit row per (subject HMAC, window), with counts
-- only — no subject, no address, no HMAC.

GRANT CREATE ON SCHEMA maint TO lease_maint_definer;
SET LOCAL ROLE lease_maint_definer;

CREATE OR REPLACE FUNCTION maint.purge_expired() RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_origin CONSTANT timestamptz := TIMESTAMPTZ '2000-01-01 00:00:00+00';
    v_cutoff timestamptz := date_bin(interval '15 minutes', now(), TIMESTAMPTZ '2000-01-01 00:00:00+00')
                            - interval '15 minutes';
    v_sessions integer;
    v_windows integer;
    v_failures integer;
    v_limits integer;
    v_result jsonb;
BEGIN
    WITH gone AS (
        DELETE FROM app.sessions s WHERE s.idle_expires_at <= now() RETURNING 1
    ) SELECT count(*) INTO v_sessions FROM gone;

    INSERT INTO app.audit_log (actor_user_id, action, outcome, detail)
    SELECT NULL, 'auth.login_failures', 'failed',
           jsonb_build_object('window_start', w.window_start, 'window_seconds', 900,
                              'failures', w.failures, 'sources', w.sources)
    FROM (
        SELECT date_bin(interval '15 minutes', f.occurred_at, c_origin) AS window_start,
               count(*) AS failures,
               count(DISTINCT f.source_hmac) AS sources
        FROM app.auth_failures f
        WHERE f.occurred_at < v_cutoff
        GROUP BY f.subject_hmac, date_bin(interval '15 minutes', f.occurred_at, c_origin)
    ) w
    ORDER BY w.window_start;
    GET DIAGNOSTICS v_windows = ROW_COUNT;

    WITH gone AS (
        DELETE FROM app.auth_failures f WHERE f.occurred_at < v_cutoff RETURNING 1
    ) SELECT count(*) INTO v_failures FROM gone;

    WITH gone AS (
        DELETE FROM app.rate_limit_state r
        WHERE r.updated_at < now() - interval '24 hours' RETURNING 1
    ) SELECT count(*) INTO v_limits FROM gone;

    v_result := jsonb_build_object(
        'sessions', v_sessions, 'auth_failures', v_failures,
        'auth_failure_windows', v_windows, 'rate_limit_state', v_limits);
    INSERT INTO app.audit_log (actor_user_id, action, outcome, detail)
    VALUES (NULL, 'maint.purge', 'ok', v_result);
    RETURN v_result;
END
$$;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA maint FROM lease_maint_definer;
