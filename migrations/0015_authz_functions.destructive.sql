-- 0015 — authz functions of Phase 3b: archiving, re-processing, reserved roles, service
-- principals, login limits. Design: docs/design/phase3b-plan.md sections 8.1, 8.2, 8.5.
-- Destructive only by name: the three-argument authz.record_auth_failure is replaced by the
-- seven-argument one (the old signature would keep a second, unlimited write path).
--
-- The functions are owned by lease_authz_definer. Replacing them needs the owner's rights, so
-- this file works as that role (SET LOCAL ROLE, ends with the transaction), with CREATE on the
-- schema only for that moment. Conventions of 0007 apply unchanged.

GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- ------------------------------------------------------------------ helpers

-- The current user's ID if that user exists, is active, and is a person; otherwise NULL.
CREATE OR REPLACE FUNCTION authz._actor() RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id FROM app.users u WHERE u.id = authz._ctx() AND u.is_active AND NOT u.is_service
$$;

-- True for a person: an existing user that is not a service principal. Unknown users and
-- service principals get the same answer.
CREATE FUNCTION authz._is_person(p_user_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (SELECT 1 FROM app.users u WHERE u.id = p_user_id AND NOT u.is_service)
$$;

-- The rule of the ARCHIVE_AWARE_SELECT policy, for one contract and one actor. A definer
-- function does not see through the caller's RLS, so it checks this itself.
CREATE FUNCTION authz._can_read_contract(p_actor uuid, p_contract_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM app.contracts c
        WHERE c.id = p_contract_id
          AND (authz._holds(p_actor, 'contract:read_all')
               OR (c.archived AND authz._holds(p_actor, 'contract:archive'))
               OR (NOT c.archived
                   AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = p_actor)
                        OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid
                            AND authz._holds(p_actor, 'contract:assign_city')))))
    )
$$;

-- A role that only the bootstrap procedure (contract:read_all, OPEN-16) or the migration
-- (contract:ingest, the service principal) may hand out.
CREATE FUNCTION authz._is_reserved_role(p_role_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM app.role_permissions rp
        JOIN app.permissions p ON p.id = rp.permission_id
        WHERE rp.role_id = p_role_id AND p.code IN ('contract:read_all', 'contract:ingest')
    )
$$;

-- ------------------------------------------------------------------ login and sessions

-- As in 0007, but a service principal never resolves, and a FAILED attempt is not audited here:
-- failures are counted in app.auth_failures and audited in aggregate by the purge (F-51).
CREATE OR REPLACE FUNCTION authz.resolve_login(p_external_subject text) RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_user uuid;
BEGIN
    IF p_external_subject IS NOT NULL AND char_length(p_external_subject) BETWEEN 1 AND 255 THEN
        SELECT u.id INTO v_user
        FROM app.users u
        WHERE u.external_subject = p_external_subject AND u.is_active AND NOT u.is_service;
    END IF;
    IF v_user IS NOT NULL THEN
        PERFORM authz._audit(v_user, 'auth.login', 'ok', NULL, NULL, NULL, NULL);
    END IF;
    RETURN v_user;
END
$$;

CREATE OR REPLACE FUNCTION authz.create_session(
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
    IF NOT EXISTS (SELECT 1 FROM app.users u WHERE u.id = p_user_id AND u.is_active AND NOT u.is_service) THEN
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

CREATE OR REPLACE FUNCTION authz.resolve_session(p_token_hash bytea) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT s.user_id
    FROM app.sessions s
    JOIN app.users u ON u.id = s.user_id
    WHERE s.token_hash = p_token_hash
      AND s.absolute_expires_at > now()
      AND s.idle_expires_at > now()
      AND u.is_active
      AND NOT u.is_service
$$;

-- Seconds until a source that failed too often may try again; 0 when it is not locked.
CREATE FUNCTION authz.check_source_lockout(
    p_source_hmac bytea, p_max_failures integer, p_window_seconds integer
) RETURNS integer
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_nth timestamptz;
BEGIN
    PERFORM authz._check_lockout_arguments(p_source_hmac, p_max_failures, p_window_seconds);
    SELECT f.occurred_at INTO v_nth
    FROM app.auth_failures f
    WHERE f.source_hmac = p_source_hmac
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

-- The global circuit over fixed windows of p_window_seconds (aligned to 2000-01-01 UTC): more
-- than p_threshold failures in the current window open it for the rest of that window and the
-- whole next one. Returns the seconds until it closes; 0 when it is closed.
CREATE FUNCTION authz._circuit_seconds(p_threshold integer, p_window_seconds integer) RETURNS integer
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_window interval := make_interval(secs => p_window_seconds);
    v_start timestamptz := date_bin(make_interval(secs => p_window_seconds), now(),
                                    TIMESTAMPTZ '2000-01-01 00:00:00+00');
    v_count bigint;
BEGIN
    SELECT count(*) INTO v_count FROM app.auth_failures f WHERE f.occurred_at >= v_start;
    IF v_count > p_threshold THEN
        RETURN greatest(1, ceil(extract(epoch FROM v_start + 2 * v_window - now()))::integer);
    END IF;
    SELECT count(*) INTO v_count
    FROM app.auth_failures f
    WHERE f.occurred_at >= v_start - v_window AND f.occurred_at < v_start;
    IF v_count > p_threshold THEN
        RETURN greatest(1, ceil(extract(epoch FROM v_start + v_window - now()))::integer);
    END IF;
    RETURN 0;
END
$$;

-- One failed login. While the global circuit is open nothing is recorded and the seconds until
-- it closes are returned (the API answers 429). Otherwise one row is stored; reaching a limit
-- writes one audit row (counts only: no subject, no address, no HMAC); the return value is the
-- circuit's seconds after this failure (non-zero if this failure opened it).
CREATE FUNCTION authz.record_auth_failure(
    p_subject_hmac bytea, p_source_hmac bytea,
    p_max_failures integer, p_source_max_failures integer, p_window_seconds integer,
    p_circuit_threshold integer, p_circuit_window_seconds integer
) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_circuit integer;
    v_count bigint;
BEGIN
    PERFORM authz._check_lockout_arguments(p_subject_hmac, p_max_failures, p_window_seconds);
    PERFORM authz._check_lockout_arguments(p_source_hmac, p_source_max_failures, p_window_seconds);
    IF p_circuit_threshold IS NULL OR p_circuit_threshold NOT BETWEEN 1 AND 10000
       OR p_circuit_window_seconds IS NULL OR p_circuit_window_seconds NOT BETWEEN 60 AND 450 THEN
        RAISE EXCEPTION 'invalid circuit arguments' USING ERRCODE = '22023';
    END IF;

    v_circuit := authz._circuit_seconds(p_circuit_threshold, p_circuit_window_seconds);
    IF v_circuit > 0 THEN
        RETURN v_circuit;
    END IF;

    INSERT INTO app.auth_failures (subject_hmac, source_hmac) VALUES (p_subject_hmac, p_source_hmac);

    SELECT count(*) INTO v_count
    FROM app.auth_failures f
    WHERE f.subject_hmac = p_subject_hmac
      AND f.occurred_at > now() - make_interval(secs => p_window_seconds);
    IF v_count = p_max_failures THEN
        PERFORM authz._audit(NULL, 'auth.lockout', 'denied', 'too_many_failures', NULL, NULL,
                             jsonb_build_object('failures', v_count, 'window_seconds', p_window_seconds));
    END IF;

    SELECT count(*) INTO v_count
    FROM app.auth_failures f
    WHERE f.source_hmac = p_source_hmac
      AND f.occurred_at > now() - make_interval(secs => p_window_seconds);
    IF v_count = p_source_max_failures THEN
        PERFORM authz._audit(NULL, 'auth.source_lockout', 'denied', 'too_many_failures', NULL, NULL,
                             jsonb_build_object('failures', v_count, 'window_seconds', p_window_seconds));
    END IF;

    SELECT count(*) INTO v_count
    FROM app.auth_failures f
    WHERE f.occurred_at >= date_bin(make_interval(secs => p_circuit_window_seconds), now(),
                                    TIMESTAMPTZ '2000-01-01 00:00:00+00');
    IF v_count = p_circuit_threshold + 1 THEN
        PERFORM authz._audit(NULL, 'auth.circuit_open', 'denied', 'too_many_failures', NULL, NULL,
                             jsonb_build_object('failures', v_count,
                                                'window_seconds', p_circuit_window_seconds));
    END IF;
    RETURN authz._circuit_seconds(p_circuit_threshold, p_circuit_window_seconds);
END
$$;

DROP FUNCTION authz.record_auth_failure(bytea, integer, integer);

-- ------------------------------------------------------------------ roles and cities

CREATE OR REPLACE FUNCTION authz.grant_role(p_user_id uuid, p_role_id uuid) RETURNS text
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
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.roles r WHERE r.id = p_role_id) THEN
        RETURN authz._reject(c_action, 'unknown_role', 'user', p_user_id::text);
    END IF;
    -- contract:read_all only through the bootstrap path (OPEN-16), even for an actor who holds it.
    IF authz._is_reserved_role(p_role_id) THEN
        RETURN authz._reject(c_action, 'reserved_role', 'user', p_user_id::text);
    END IF;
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

CREATE OR REPLACE FUNCTION authz.revoke_role(p_user_id uuid, p_role_id uuid) RETURNS text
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
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    IF authz._is_reserved_role(p_role_id) THEN
        RETURN authz._reject(c_action, 'reserved_role', 'user', p_user_id::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.user_roles ur WHERE ur.user_id = p_user_id AND ur.role_id = p_role_id) THEN
        RETURN authz._reject(c_action, 'no_change', 'user', p_user_id::text);
    END IF;
    -- At least one active person must still be able to manage users afterwards.
    IF NOT EXISTS (
        SELECT 1
        FROM app.users u
        JOIN app.user_roles ur       ON ur.user_id = u.id
        JOIN app.role_permissions rp ON rp.role_id = ur.role_id
        JOIN app.permissions p       ON p.id = rp.permission_id
        WHERE u.is_active AND NOT u.is_service AND p.code = 'user:manage'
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

CREATE OR REPLACE FUNCTION authz.grant_city(p_user_id uuid, p_city_id uuid) RETURNS text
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
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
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

CREATE OR REPLACE FUNCTION authz.revoke_city(p_user_id uuid, p_city_id uuid) RETURNS text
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
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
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

-- ------------------------------------------------------------------ contract city (3a, changed)
-- As in 0007, plus: an archived contract is read-only (T46), so it is neither assigned nor moved
-- ('rejected:archived'); unarchive it first.

CREATE OR REPLACE FUNCTION authz.assign_contract_city(p_contract_id uuid, p_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.assign_city';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_archived boolean;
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
    SELECT c.city_id, c.archived INTO v_current, v_archived
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and one that already has a city get the same answer.
    IF v_current IS DISTINCT FROM c_unassigned THEN
        RETURN authz._reject(c_action, 'not_unassigned', 'contract', p_contract_id::text);
    END IF;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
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

CREATE OR REPLACE FUNCTION authz.move_contract(p_contract_id uuid, p_target_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.move';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_archived boolean;
    v_denied text := authz._authorize(c_action, 'contract:change_city', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_target_city_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    SELECT c.city_id, c.archived INTO v_current, v_archived
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and an unassigned one get the same answer.
    IF v_current IS NULL OR v_current = c_unassigned THEN
        RETURN authz._reject(c_action, 'invalid_contract', 'contract', p_contract_id::text);
    END IF;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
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

-- ------------------------------------------------------------------ archiving (OPEN-5)

-- The only way to archive a contract. Its derived rows follow through the foreign key cascade
-- in the same transaction. The reason is a code, so the audit row holds no free text.
CREATE FUNCTION authz.archive_contract(p_contract_id uuid, p_reason text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.archive';
    v_actor uuid;
    v_archived boolean;
    v_denied text := authz._authorize(c_action, 'contract:archive', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ('erroneous_document', 'duplicate', 'not_a_contract', 'other') THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', p_contract_id::text);
    END IF;
    -- An unknown contract and one the actor may not read get the same answer.
    IF NOT authz._can_read_contract(v_actor, p_contract_id) THEN
        RETURN authz._reject(c_action, 'invalid_contract', 'contract', p_contract_id::text);
    END IF;
    SELECT c.archived INTO v_archived FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'no_change', 'contract', p_contract_id::text);
    END IF;
    UPDATE app.contracts c
    SET archived = true, archived_at = now(), archived_by = v_actor
    WHERE c.id = p_contract_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', p_reason, 'contract', p_contract_id::text, NULL);
    RETURN 'ok';
END
$$;

CREATE FUNCTION authz.unarchive_contract(p_contract_id uuid, p_reason text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.unarchive';
    v_actor uuid;
    v_archived boolean;
    v_denied text := authz._authorize(c_action, 'contract:archive', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ('archived_in_error', 'other') THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', p_contract_id::text);
    END IF;
    IF NOT authz._can_read_contract(v_actor, p_contract_id) THEN
        RETURN authz._reject(c_action, 'invalid_contract', 'contract', p_contract_id::text);
    END IF;
    SELECT c.archived INTO v_archived FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    IF NOT v_archived THEN
        RETURN authz._reject(c_action, 'no_change', 'contract', p_contract_id::text);
    END IF;
    UPDATE app.contracts c
    SET archived = false, archived_at = NULL, archived_by = NULL
    WHERE c.id = p_contract_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', p_reason, 'contract', p_contract_id::text, NULL);
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ re-processing (ADR-0007)

-- The only way a person opens an ingestion job: one 'reprocess' job for the latest document
-- version of a contract the actor may read. Idempotent per content (at most one open job).
CREATE FUNCTION authz.request_reprocess(p_contract_id uuid, p_reason text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.reprocess';
    v_actor uuid;
    v_city uuid;
    v_archived boolean;
    v_document uuid;
    v_sha256 bytea;
    v_job uuid;
    v_denied text := authz._authorize(c_action, 'contract:reprocess', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ('model_change', 'extraction_error', 'other') THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', p_contract_id::text);
    END IF;
    IF NOT authz._can_read_contract(v_actor, p_contract_id) THEN
        RETURN authz._reject(c_action, 'invalid_contract', 'contract', p_contract_id::text);
    END IF;
    SELECT c.city_id, c.archived INTO v_city, v_archived FROM app.contracts c WHERE c.id = p_contract_id;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
    END IF;
    SELECT d.id, d.content_sha256 INTO v_document, v_sha256
    FROM app.contract_documents d
    WHERE d.contract_id = p_contract_id
    ORDER BY d.version DESC
    LIMIT 1;
    IF v_document IS NULL THEN
        RETURN authz._reject(c_action, 'no_document', 'contract', p_contract_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.ingestion_jobs j
               WHERE j.content_sha256 = v_sha256 AND j.status IN ('queued', 'running')) THEN
        RETURN authz._reject(c_action, 'no_change', 'contract', p_contract_id::text);
    END IF;
    INSERT INTO app.ingestion_jobs
        (contract_id, city_id, archived, document_id, content_sha256, kind, reason, submitted_by)
    VALUES (p_contract_id, v_city, false, v_document, v_sha256, 'reprocess', p_reason, v_actor)
    RETURNING id INTO v_job;
    PERFORM authz._audit(v_actor, c_action, 'ok', p_reason, 'contract', p_contract_id::text,
                         jsonb_build_object('job_id', v_job));
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ privileges
REVOKE ALL ON FUNCTION
    authz._is_person(uuid),
    authz._can_read_contract(uuid, uuid),
    authz._is_reserved_role(uuid),
    authz._circuit_seconds(integer, integer),
    authz.check_source_lockout(bytea, integer, integer),
    authz.record_auth_failure(bytea, bytea, integer, integer, integer, integer, integer),
    authz.archive_contract(uuid, text),
    authz.unarchive_contract(uuid, text),
    authz.request_reprocess(uuid, text)
FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
    authz.check_source_lockout(bytea, integer, integer),
    authz.record_auth_failure(bytea, bytea, integer, integer, integer, integer, integer),
    authz.archive_contract(uuid, text),
    authz.unarchive_contract(uuid, text),
    authz.request_reprocess(uuid, text)
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
