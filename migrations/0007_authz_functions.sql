-- 0007 — the authz functions: the only way to log in, to keep a session, and to change
-- authorization data. Design: docs/design/phase3a-plan.md section 8.
--
-- Every function: SECURITY DEFINER, owned by the NOLOGIN role lease_authz_definer, pinned
-- search_path, every object schema-qualified, EXECUTE revoked from PUBLIC and granted only to
-- lease_app_rw. Functions that act for a person read the actor from the transaction context
-- (never from an argument), require an ACTIVE actor, re-check the permission here, and write
-- exactly one audit row in the same transaction.
--
-- A refusal is a returned code ('denied:…', 'rejected:…'), not an exception, so the audit row
-- of the refusal commits with the caller's transaction. Success returns 'ok'.

-- ------------------------------------------------------------------ internal helpers
-- Not executable by the runtime role; called only from the functions below.

CREATE FUNCTION authz._ctx() RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
$$;

-- The current user's ID if that user exists and is active; otherwise NULL.
CREATE FUNCTION authz._actor() RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id FROM app.users u WHERE u.id = authz._ctx() AND u.is_active
$$;

CREATE FUNCTION authz._holds(p_user_id uuid, p_code text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM app.users u
        JOIN app.user_roles ur       ON ur.user_id = u.id
        JOIN app.role_permissions rp ON rp.role_id = ur.role_id
        JOIN app.permissions p       ON p.id = rp.permission_id
        WHERE u.id = p_user_id AND u.is_active AND p.code = p_code
    )
$$;

CREATE FUNCTION authz._audit(
    p_actor uuid, p_action text, p_outcome text, p_reason text,
    p_target_type text, p_target_id text, p_detail jsonb
) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    INSERT INTO app.audit_log (actor_user_id, action, outcome, reason_code, target_type, target_id, detail)
    VALUES (p_actor, p_action, p_outcome, p_reason, p_target_type, p_target_id, p_detail)
$$;

-- Checks "active actor holding p_permission". Returns NULL when allowed; otherwise writes the
-- audit row of the denial and returns its code.
CREATE FUNCTION authz._authorize(
    p_action text, p_permission text, p_target_type text, p_target_id text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_actor uuid := authz._actor();
BEGIN
    IF v_actor IS NULL THEN
        -- Unknown, inactive, or missing context: recorded without an actor.
        PERFORM authz._audit(NULL, p_action, 'denied', 'no_actor', p_target_type, p_target_id, NULL);
        RETURN 'denied:no_actor';
    END IF;
    IF NOT authz._holds(v_actor, p_permission) THEN
        PERFORM authz._audit(v_actor, p_action, 'denied', 'permission', p_target_type, p_target_id, NULL);
        RETURN 'denied:permission';
    END IF;
    RETURN NULL;
END
$$;

CREATE FUNCTION authz._reject(
    p_action text, p_reason text, p_target_type text, p_target_id text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    PERFORM authz._audit(authz._actor(), p_action, 'rejected', p_reason, p_target_type, p_target_id, NULL);
    RETURN 'rejected:' || p_reason;
END
$$;

-- Normalized spelling of a city name: trimmed, lower case, single spaces, Arabic letter forms
-- unified (alef with hamza or madda -> alef, alef maksura -> yeh, teh marbuta -> heh),
-- diacritics and tatweel removed. Letters are written as code points.
CREATE FUNCTION authz.normalize_city_name(p_name text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT btrim(regexp_replace(
        regexp_replace(
            translate(lower(coalesce(p_name, '')),
                      U&'\0623\0625\0622\0649\0629',
                      U&'\0627\0627\0627\064A\0647'),
            U&'[\064B-\0652\0640]', '', 'g'),
        '\s+', ' ', 'g'))
$$;

-- ------------------------------------------------------------------ login and sessions

-- The user ID for an ACTIVE user with this identity-provider subject; otherwise NULL.
-- Unknown and inactive are not distinguished. Audited without the subject.
CREATE FUNCTION authz.resolve_login(p_external_subject text) RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_user uuid;
BEGIN
    IF p_external_subject IS NOT NULL AND char_length(p_external_subject) BETWEEN 1 AND 255 THEN
        SELECT u.id INTO v_user
        FROM app.users u
        WHERE u.external_subject = p_external_subject AND u.is_active;
    END IF;
    PERFORM authz._audit(v_user, 'auth.login', CASE WHEN v_user IS NULL THEN 'failed' ELSE 'ok' END,
                         NULL, NULL, NULL, NULL);
    RETURN v_user;
END
$$;

CREATE FUNCTION authz._check_lockout_arguments(
    p_subject_hmac bytea, p_max_failures integer, p_window_seconds integer
) RETURNS void
    LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_subject_hmac IS NULL OR octet_length(p_subject_hmac) <> 32
       OR p_max_failures IS NULL OR p_max_failures NOT BETWEEN 1 AND 100
       OR p_window_seconds IS NULL OR p_window_seconds NOT BETWEEN 60 AND 86400 THEN
        RAISE EXCEPTION 'invalid lockout arguments' USING ERRCODE = '22023';
    END IF;
END
$$;

-- Seconds until a locked subject may try again; 0 when it is not locked. A subject is locked
-- while p_max_failures failures lie inside the window.
CREATE FUNCTION authz.check_auth_lockout(
    p_subject_hmac bytea, p_max_failures integer, p_window_seconds integer
) RETURNS integer
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_nth timestamptz;
BEGIN
    PERFORM authz._check_lockout_arguments(p_subject_hmac, p_max_failures, p_window_seconds);
    SELECT f.occurred_at INTO v_nth
    FROM app.auth_failures f
    WHERE f.subject_hmac = p_subject_hmac
      AND f.occurred_at > now() - make_interval(secs => p_window_seconds)
    ORDER BY f.occurred_at DESC
    OFFSET p_max_failures - 1
    LIMIT 1;
    IF v_nth IS NULL THEN
        RETURN 0;
    END IF;
    RETURN greatest(1, ceil(extract(epoch FROM v_nth + make_interval(secs => p_window_seconds) - now()))::integer);
END
$$;

CREATE FUNCTION authz.record_auth_failure(
    p_subject_hmac bytea, p_max_failures integer, p_window_seconds integer
) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_count integer;
BEGIN
    PERFORM authz._check_lockout_arguments(p_subject_hmac, p_max_failures, p_window_seconds);
    INSERT INTO app.auth_failures (subject_hmac) VALUES (p_subject_hmac);
    SELECT count(*) INTO v_count
    FROM app.auth_failures f
    WHERE f.subject_hmac = p_subject_hmac
      AND f.occurred_at > now() - make_interval(secs => p_window_seconds);
    IF v_count = p_max_failures THEN
        -- The lockout begins with this failure. Counts only: no subject, no HMAC.
        PERFORM authz._audit(NULL, 'auth.lockout', 'denied', 'too_many_failures', NULL, NULL,
                             jsonb_build_object('failures', v_count, 'window_seconds', p_window_seconds));
    END IF;
END
$$;

-- Starts a session for an active user. Stores the SHA-256 of the token, never the token.
CREATE FUNCTION authz.create_session(
    p_user_id uuid, p_token_hash bytea, p_absolute_seconds integer, p_idle_seconds integer
) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_token_hash IS NULL OR octet_length(p_token_hash) <> 32
       OR p_absolute_seconds IS NULL OR p_absolute_seconds NOT BETWEEN 1 AND 86400
       OR p_idle_seconds IS NULL OR p_idle_seconds NOT BETWEEN 1 AND p_absolute_seconds THEN
        RAISE EXCEPTION 'invalid session arguments' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.users u WHERE u.id = p_user_id AND u.is_active) THEN
        PERFORM authz._audit(NULL, 'session.create', 'failed', NULL, NULL, NULL, NULL);
        RETURN false;
    END IF;
    INSERT INTO app.sessions (token_hash, user_id, absolute_expires_at, idle_seconds, idle_expires_at)
    VALUES (p_token_hash, p_user_id,
            now() + make_interval(secs => p_absolute_seconds),
            p_idle_seconds,
            now() + make_interval(secs => p_idle_seconds));
    PERFORM authz._audit(p_user_id, 'session.create', 'ok', NULL, NULL, NULL, NULL);
    RETURN true;
END
$$;

-- The user of a session that exists, has passed neither expiry, and belongs to an active user;
-- otherwise NULL, with no difference between the cases. The only read path to app.sessions.
CREATE FUNCTION authz.resolve_session(p_token_hash bytea) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT s.user_id
    FROM app.sessions s
    JOIN app.users u ON u.id = s.user_id
    WHERE s.token_hash = p_token_hash
      AND s.absolute_expires_at > now()
      AND s.idle_expires_at > now()
      AND u.is_active
$$;

-- Moves the idle expiry forward, never past the absolute expiry. An expired session stays expired.
CREATE FUNCTION authz.touch_session(p_token_hash bytea) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    UPDATE app.sessions s
    SET last_used_at = now(),
        idle_expires_at = least(now() + make_interval(secs => s.idle_seconds), s.absolute_expires_at)
    WHERE s.token_hash = p_token_hash
      AND s.absolute_expires_at > now()
      AND s.idle_expires_at > now()
$$;

CREATE FUNCTION authz.end_session(p_token_hash bytea) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_user uuid;
BEGIN
    DELETE FROM app.sessions s WHERE s.token_hash = p_token_hash RETURNING s.user_id INTO v_user;
    IF v_user IS NOT NULL THEN
        PERFORM authz._audit(v_user, 'session.end', 'ok', NULL, NULL, NULL, NULL);
    END IF;
END
$$;

-- ------------------------------------------------------------------ roles

CREATE FUNCTION authz.grant_role(p_user_id uuid, p_role_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'role.grant';
    v_actor uuid;
    v_denied text := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_user_id IS NULL OR p_role_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.users u WHERE u.id = p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.roles r WHERE r.id = p_role_id) THEN
        RETURN authz._reject(c_action, 'unknown_role', 'user', p_user_id::text);
    END IF;
    -- An actor cannot hand out a permission the actor does not hold.
    IF EXISTS (
        SELECT 1
        FROM app.role_permissions rp
        JOIN app.permissions p ON p.id = rp.permission_id
        WHERE rp.role_id = p_role_id AND NOT authz._holds(v_actor, p.code)
    ) THEN
        RETURN authz._reject(c_action, 'exceeds_actor', 'user', p_user_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.user_roles ur WHERE ur.user_id = p_user_id AND ur.role_id = p_role_id) THEN
        RETURN authz._reject(c_action, 'no_change', 'user', p_user_id::text);
    END IF;
    INSERT INTO app.user_roles (user_id, role_id, granted_by) VALUES (p_user_id, p_role_id, v_actor);
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', p_user_id::text,
                         jsonb_build_object('role_id', p_role_id));
    RETURN 'ok';
END
$$;

CREATE FUNCTION authz.revoke_role(p_user_id uuid, p_role_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'role.revoke';
    v_actor uuid;
    v_denied text := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_user_id IS NULL OR p_role_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.user_roles ur WHERE ur.user_id = p_user_id AND ur.role_id = p_role_id) THEN
        RETURN authz._reject(c_action, 'no_change', 'user', p_user_id::text);
    END IF;
    -- At least one active user must still be able to manage users afterwards.
    IF NOT EXISTS (
        SELECT 1
        FROM app.users u
        JOIN app.user_roles ur       ON ur.user_id = u.id
        JOIN app.role_permissions rp ON rp.role_id = ur.role_id
        JOIN app.permissions p       ON p.id = rp.permission_id
        WHERE u.is_active AND p.code = 'user:manage'
          AND NOT (ur.user_id = p_user_id AND ur.role_id = p_role_id)
    ) THEN
        RETURN authz._reject(c_action, 'last_manager', 'user', p_user_id::text);
    END IF;
    DELETE FROM app.user_roles ur WHERE ur.user_id = p_user_id AND ur.role_id = p_role_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', p_user_id::text,
                         jsonb_build_object('role_id', p_role_id));
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ city grants

CREATE FUNCTION authz.grant_city(p_user_id uuid, p_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'city.grant';
    v_actor uuid;
    v_denied text := authz._authorize(c_action, 'user:manage_cities', 'user', p_user_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_user_id IS NULL OR p_city_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.users u WHERE u.id = p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    -- Unknown city and the reserved system city get the same answer.
    IF NOT EXISTS (SELECT 1 FROM app.cities c WHERE c.id = p_city_id AND NOT c.is_system) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'user', p_user_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.user_cities uc WHERE uc.user_id = p_user_id AND uc.city_id = p_city_id) THEN
        RETURN authz._reject(c_action, 'no_change', 'user', p_user_id::text);
    END IF;
    INSERT INTO app.user_cities (user_id, city_id, granted_by) VALUES (p_user_id, p_city_id, v_actor);
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', p_user_id::text,
                         jsonb_build_object('city_id', p_city_id));
    RETURN 'ok';
END
$$;

CREATE FUNCTION authz.revoke_city(p_user_id uuid, p_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'city.revoke';
    v_actor uuid;
    v_denied text := authz._authorize(c_action, 'user:manage_cities', 'user', p_user_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_user_id IS NULL OR p_city_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.cities c WHERE c.id = p_city_id AND NOT c.is_system) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.user_cities uc WHERE uc.user_id = p_user_id AND uc.city_id = p_city_id) THEN
        RETURN authz._reject(c_action, 'no_change', 'user', p_user_id::text);
    END IF;
    DELETE FROM app.user_cities uc WHERE uc.user_id = p_user_id AND uc.city_id = p_city_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', p_user_id::text,
                         jsonb_build_object('city_id', p_city_id));
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ a contract's city

-- The only way to give an unassigned contract its city (UNASSIGNED -> city). Derived rows
-- follow through the composite foreign key cascade in the same transaction.
CREATE FUNCTION authz.assign_contract_city(p_contract_id uuid, p_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.assign_city';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_suggested uuid;
    v_denied text := authz._authorize(c_action, 'contract:assign_city', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_city_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    SELECT c.city_id INTO v_current FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and one that already has a city get the same answer.
    IF v_current IS DISTINCT FROM c_unassigned THEN
        RETURN authz._reject(c_action, 'not_unassigned', 'contract', p_contract_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.cities c WHERE c.id = p_city_id AND NOT c.is_system) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'contract', p_contract_id::text);
    END IF;
    SELECT s.suggested_city_id INTO v_suggested
    FROM app.city_suggestions s
    WHERE s.contract_id = p_contract_id
    ORDER BY s.created_at DESC, s.id
    LIMIT 1;
    UPDATE app.contracts c SET city_id = p_city_id WHERE c.id = p_contract_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'contract', p_contract_id::text,
        jsonb_build_object(
            'from_city_id', c_unassigned,
            'to_city_id', p_city_id,
            'suggestion', CASE WHEN v_suggested IS NULL THEN 'no_suggestion'
                               WHEN v_suggested = p_city_id THEN 'confirmed'
                               ELSE 'corrected' END));
    RETURN 'ok';
END
$$;

-- The only way to move a contract from one city to another. Never from or to UNASSIGNED.
CREATE FUNCTION authz.move_contract(p_contract_id uuid, p_target_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.move';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_denied text := authz._authorize(c_action, 'contract:change_city', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_target_city_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    SELECT c.city_id INTO v_current FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and an unassigned one get the same answer.
    IF v_current IS NULL OR v_current = c_unassigned THEN
        RETURN authz._reject(c_action, 'invalid_contract', 'contract', p_contract_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.cities c WHERE c.id = p_target_city_id AND NOT c.is_system) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'contract', p_contract_id::text);
    END IF;
    IF v_current = p_target_city_id THEN
        RETURN authz._reject(c_action, 'no_change', 'contract', p_contract_id::text);
    END IF;
    UPDATE app.contracts c SET city_id = p_target_city_id WHERE c.id = p_contract_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'contract', p_contract_id::text,
        jsonb_build_object('from_city_id', v_current, 'to_city_id', p_target_city_id));
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ the city list (OPEN-20)

CREATE FUNCTION authz.add_city(p_code text, p_name text, p_name_ar text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'city.add';
    v_actor uuid;
    v_id uuid;
    v_denied text := authz._authorize(c_action, 'city:manage', 'city', NULL);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_code IS NULL OR p_code !~ '^[A-Z][A-Z0-9_]{1,31}$'
       OR p_name IS NULL OR char_length(btrim(p_name)) NOT BETWEEN 1 AND 100
       OR p_name_ar IS NULL OR char_length(btrim(p_name_ar)) NOT BETWEEN 1 AND 100 THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'city', NULL);
    END IF;
    IF EXISTS (SELECT 1 FROM app.cities c
               WHERE c.code = p_code OR c.name = btrim(p_name) OR c.name_ar = btrim(p_name_ar)) THEN
        RETURN authz._reject(c_action, 'duplicate', 'city', NULL);
    END IF;
    -- is_system is never set here; the reserved row is the only system city (table constraint).
    INSERT INTO app.cities (code, name, name_ar)
    VALUES (p_code, btrim(p_name), btrim(p_name_ar))
    RETURNING id INTO v_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'city', v_id::text, NULL);
    RETURN 'ok';
END
$$;

CREATE FUNCTION authz.add_city_variant(p_city_id uuid, p_variant text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'city.add_variant';
    v_actor uuid;
    v_normalized text := authz.normalize_city_name(p_variant);
    v_denied text := authz._authorize(c_action, 'city:manage', 'city', p_city_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_city_id IS NULL OR p_variant IS NULL
       OR char_length(btrim(p_variant)) NOT BETWEEN 1 AND 100
       OR char_length(v_normalized) NOT BETWEEN 1 AND 100 THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'city', p_city_id::text);
    END IF;
    -- System cities are immutable; unknown and system get the same answer.
    IF NOT EXISTS (SELECT 1 FROM app.cities c WHERE c.id = p_city_id AND NOT c.is_system) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'city', p_city_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.city_variants v WHERE v.normalized = v_normalized) THEN
        RETURN authz._reject(c_action, 'duplicate', 'city', p_city_id::text);
    END IF;
    INSERT INTO app.city_variants (city_id, variant, normalized)
    VALUES (p_city_id, btrim(p_variant), v_normalized);
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'city', p_city_id::text, NULL);
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ privileges and ownership
-- EXECUTE: nobody by default (also revoked explicitly), then the runtime group for the public
-- functions only. The helpers (names starting with "_") stay with their owner.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA authz FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
    authz.resolve_login(text),
    authz.check_auth_lockout(bytea, integer, integer),
    authz.record_auth_failure(bytea, integer, integer),
    authz.create_session(uuid, bytea, integer, integer),
    authz.resolve_session(bytea),
    authz.touch_session(bytea),
    authz.end_session(bytea),
    authz.grant_role(uuid, uuid),
    authz.revoke_role(uuid, uuid),
    authz.grant_city(uuid, uuid),
    authz.revoke_city(uuid, uuid),
    authz.assign_contract_city(uuid, uuid),
    authz.move_contract(uuid, uuid),
    authz.add_city(text, text, text),
    authz.add_city_variant(uuid, text)
TO lease_app_rw;

-- Hand every function to the NOLOGIN definer role. The new owner needs CREATE on the schema
-- only for the moment of the transfer; it is taken back in the same transaction.
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
ALTER FUNCTION authz._ctx() OWNER TO lease_authz_definer;
ALTER FUNCTION authz._actor() OWNER TO lease_authz_definer;
ALTER FUNCTION authz._holds(uuid, text) OWNER TO lease_authz_definer;
ALTER FUNCTION authz._audit(uuid, text, text, text, text, text, jsonb) OWNER TO lease_authz_definer;
ALTER FUNCTION authz._authorize(text, text, text, text) OWNER TO lease_authz_definer;
ALTER FUNCTION authz._reject(text, text, text, text) OWNER TO lease_authz_definer;
ALTER FUNCTION authz._check_lockout_arguments(bytea, integer, integer) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.normalize_city_name(text) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.resolve_login(text) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.check_auth_lockout(bytea, integer, integer) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.record_auth_failure(bytea, integer, integer) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.create_session(uuid, bytea, integer, integer) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.resolve_session(bytea) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.touch_session(bytea) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.end_session(bytea) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.grant_role(uuid, uuid) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.revoke_role(uuid, uuid) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.grant_city(uuid, uuid) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.revoke_city(uuid, uuid) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.assign_contract_city(uuid, uuid) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.move_contract(uuid, uuid) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.add_city(text, text, text) OWNER TO lease_authz_definer;
ALTER FUNCTION authz.add_city_variant(uuid, text) OWNER TO lease_authz_definer;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
