-- 0017 — the first-administrator procedure (finding F-50) and the only path to
-- contract:read_all (OPEN-16, decided 2026-12-14). Design: docs/design/phase3b-plan.md 8.3.
--
-- SECURITY DEFINER, owned by the NOLOGIN role lease_bootstrap_definer, pinned search_path,
-- EXECUTE only for lease_bootstrap_x (login: lease_bootstrap, used by the command-line tool
-- python -m lease_rag.infrastructure.bootstrap). There is no user context: the audit rows have
-- no actor and name the target user by ID, never by address. Each function takes a transaction
-- advisory lock, so two runs cannot both pass the "no administrator yet" check.

-- The definer calls its own helpers in authz (USAGE stays; CREATE only for this file).
GRANT USAGE ON SCHEMA authz TO lease_bootstrap_definer;
GRANT CREATE ON SCHEMA authz TO lease_bootstrap_definer;
SET LOCAL ROLE lease_bootstrap_definer;

CREATE FUNCTION authz._bootstrap_audit(
    p_action text, p_outcome text, p_reason text, p_user uuid, p_detail jsonb
) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    INSERT INTO app.audit_log (actor_user_id, action, outcome, reason_code, target_type, target_id, detail)
    VALUES (NULL, p_action, p_outcome, p_reason, 'user', p_user::text, p_detail)
$$;

-- True when the user is an active person holding user:manage (an administrator).
CREATE FUNCTION authz._bootstrap_is_administrator(p_user uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM app.users u
        JOIN app.user_roles ur       ON ur.user_id = u.id
        JOIN app.role_permissions rp ON rp.role_id = ur.role_id
        JOIN app.permissions p       ON p.id = rp.permission_id
        WHERE u.id = p_user AND u.is_active AND NOT u.is_service AND p.code = 'user:manage'
    )
$$;

-- Creates or activates the first administrator. Succeeds ONLY while no active person holds
-- user:manage. A new user gets a provisional subject; it is bound to the identity provider's
-- subject at the first OIDC login (ADR-0012, not built yet).
CREATE FUNCTION authz.bootstrap_administrator(p_email text, p_display_name text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'bootstrap.administrator';
    c_administrator CONSTANT uuid := '00000000-0000-0000-0001-000000000001';
    v_email text := lower(btrim(p_email));
    v_name text := btrim(p_display_name);
    v_user uuid;
    v_service boolean;
    v_created boolean := false;
BEGIN
    PERFORM pg_advisory_xact_lock(7203114002);
    IF v_email IS NULL OR v_email !~ '^[^@[:space:]]+@[^@[:space:]]+$'
       OR char_length(v_email) NOT BETWEEN 3 AND 320
       OR v_name IS NULL OR char_length(v_name) NOT BETWEEN 1 AND 200 THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'invalid_argument', NULL, NULL);
        RETURN 'rejected:invalid_argument';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM app.users u
        JOIN app.user_roles ur       ON ur.user_id = u.id
        JOIN app.role_permissions rp ON rp.role_id = ur.role_id
        JOIN app.permissions p       ON p.id = rp.permission_id
        WHERE u.is_active AND NOT u.is_service AND p.code = 'user:manage'
    ) THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'administrator_exists', NULL, NULL);
        RETURN 'rejected:administrator_exists';
    END IF;
    SELECT u.id, u.is_service INTO v_user, v_service FROM app.users u WHERE lower(u.email) = v_email;
    IF v_service THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'invalid_argument', NULL, NULL);
        RETURN 'rejected:invalid_argument';
    END IF;
    IF v_user IS NULL THEN
        INSERT INTO app.users (external_subject, email, display_name)
        VALUES ('pending:' || gen_random_uuid()::text, v_email, v_name)
        RETURNING id INTO v_user;
        v_created := true;
    ELSE
        UPDATE app.users u SET is_active = true WHERE u.id = v_user;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.user_roles ur
                   WHERE ur.user_id = v_user AND ur.role_id = c_administrator) THEN
        INSERT INTO app.user_roles (user_id, role_id) VALUES (v_user, c_administrator);
    END IF;
    PERFORM authz._bootstrap_audit(c_action, 'ok', NULL, v_user,
                                   jsonb_build_object('created', v_created));
    RETURN 'ok';
END
$$;

-- contract:read_all (role reader_all) for the administrator only (OPEN-16).
CREATE FUNCTION authz.bootstrap_grant_read_all(p_email text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'bootstrap.grant_read_all';
    c_reader_all CONSTANT uuid := '00000000-0000-0000-0001-000000000002';
    v_user uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(7203114002);
    SELECT u.id INTO v_user FROM app.users u
    WHERE lower(u.email) = lower(btrim(p_email)) AND NOT u.is_service;
    IF v_user IS NULL THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'unknown_user', NULL, NULL);
        RETURN 'rejected:unknown_user';
    END IF;
    IF NOT authz._bootstrap_is_administrator(v_user) THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'not_administrator', v_user, NULL);
        RETURN 'rejected:not_administrator';
    END IF;
    IF EXISTS (SELECT 1 FROM app.user_roles ur WHERE ur.user_id = v_user AND ur.role_id = c_reader_all) THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'no_change', v_user, NULL);
        RETURN 'rejected:no_change';
    END IF;
    INSERT INTO app.user_roles (user_id, role_id) VALUES (v_user, c_reader_all);
    PERFORM authz._bootstrap_audit(c_action, 'ok', NULL, v_user, NULL);
    RETURN 'ok';
END
$$;

CREATE FUNCTION authz.bootstrap_revoke_read_all(p_email text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'bootstrap.revoke_read_all';
    c_reader_all CONSTANT uuid := '00000000-0000-0000-0001-000000000002';
    v_user uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(7203114002);
    SELECT u.id INTO v_user FROM app.users u
    WHERE lower(u.email) = lower(btrim(p_email)) AND NOT u.is_service;
    IF v_user IS NULL THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'unknown_user', NULL, NULL);
        RETURN 'rejected:unknown_user';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.user_roles ur WHERE ur.user_id = v_user AND ur.role_id = c_reader_all) THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'no_change', v_user, NULL);
        RETURN 'rejected:no_change';
    END IF;
    DELETE FROM app.user_roles ur WHERE ur.user_id = v_user AND ur.role_id = c_reader_all;
    PERFORM authz._bootstrap_audit(c_action, 'ok', NULL, v_user, NULL);
    RETURN 'ok';
END
$$;

REVOKE ALL ON FUNCTION
    authz._bootstrap_audit(text, text, text, uuid, jsonb),
    authz._bootstrap_is_administrator(uuid),
    authz.bootstrap_administrator(text, text),
    authz.bootstrap_grant_read_all(text),
    authz.bootstrap_revoke_read_all(text)
FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    authz.bootstrap_administrator(text, text),
    authz.bootstrap_grant_read_all(text),
    authz.bootstrap_revoke_read_all(text)
TO lease_bootstrap_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_bootstrap_definer;
