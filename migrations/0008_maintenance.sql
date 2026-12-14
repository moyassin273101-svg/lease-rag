-- 0008 — the purge of expired system rows. Design: docs/design/phase3a-plan.md section 8.
--
-- SECURITY DEFINER, owned by the NOLOGIN role lease_maint_definer, executable only by
-- lease_maint_x. What it may delete is limited twice: by the WHERE clauses below and by the RLS
-- policies of lease_maint_definer (0006), which show it expired rows only. It touches no
-- contract data and no audit row.

CREATE FUNCTION maint.purge_expired() RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_sessions integer;
    v_failures integer;
    v_limits integer;
    v_result jsonb;
BEGIN
    WITH gone AS (
        DELETE FROM app.sessions s WHERE s.idle_expires_at <= now() RETURNING 1
    ) SELECT count(*) INTO v_sessions FROM gone;

    WITH gone AS (
        DELETE FROM app.auth_failures f
        WHERE f.occurred_at < now() - interval '15 minutes' RETURNING 1
    ) SELECT count(*) INTO v_failures FROM gone;

    WITH gone AS (
        DELETE FROM app.rate_limit_state r
        WHERE r.updated_at < now() - interval '24 hours' RETURNING 1
    ) SELECT count(*) INTO v_limits FROM gone;

    v_result := jsonb_build_object(
        'sessions', v_sessions, 'auth_failures', v_failures, 'rate_limit_state', v_limits);
    INSERT INTO app.audit_log (actor_user_id, action, outcome, detail)
    VALUES (NULL, 'maint.purge', 'ok', v_result);
    RETURN v_result;
END
$$;

REVOKE ALL ON FUNCTION maint.purge_expired() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION maint.purge_expired() TO lease_maint_x;

GRANT CREATE ON SCHEMA maint TO lease_maint_definer;
ALTER FUNCTION maint.purge_expired() OWNER TO lease_maint_definer;
REVOKE CREATE ON SCHEMA maint FROM lease_maint_definer;
