-- Phase 5b (P-15): the administrator's confirmation of a contract's city and number (OPEN-23),
-- the active flag of a city, the user administration, and the derived "renewed" status
-- (OPEN-24). docs/design/phase5b-plan.md sections 6 and 7.
--
-- Nothing is dropped and no row is deleted. lease_app_rw gets EXECUTE on the new functions and
-- no table privilege: every change runs as lease_authz_definer inside an authz function.

-- ================================================================ columns
-- A contract number counts for renewal and duplicate matching only once a person confirmed it.
-- Rows that exist keep NULL: the migration cannot know who confirmed them.
ALTER TABLE app.contracts
    ADD COLUMN number_confirmed_at timestamptz,
    ADD COLUMN number_confirmed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
    ADD CONSTRAINT contracts_number_confirmer_has_time
        CHECK (number_confirmed_by IS NULL OR number_confirmed_at IS NOT NULL),
    -- "DOC-" starts the provisional number that the registration gives a new document.
    ADD CONSTRAINT contracts_confirmed_number_not_provisional
        CHECK (number_confirmed_at IS NULL OR contract_number NOT LIKE 'DOC-%');
-- Foreign key.
CREATE INDEX contracts_number_confirmed_by_idx
    ON app.contracts (number_confirmed_by) WHERE number_confirmed_by IS NOT NULL;

-- An inactive city is kept (contracts and grants refer to it) and is no longer offered for a
-- confirmation or a new grant. The reserved city cannot be switched off.
ALTER TABLE app.cities
    ADD COLUMN is_active boolean NOT NULL DEFAULT true,
    ADD CONSTRAINT cities_system_stays_active CHECK (NOT is_system OR is_active);

-- ================================================================ privileges of the definer
GRANT UPDATE (contract_number, number_confirmed_at, number_confirmed_by)
    ON app.contracts TO lease_authz_definer;

GRANT UPDATE (name, name_ar, is_active) ON app.cities TO lease_authz_definer;
CREATE POLICY cities_authz_update ON app.cities
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER') AND NOT is_system)
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER') AND NOT is_system);

-- No suggestion of an inactive city: the loader's city list (0019) no longer shows one. The
-- loader keeps its column privileges as they are; the row is hidden by the policy.
ALTER POLICY cities_loader_select ON app.cities
    USING (is_active AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest'));

-- The user list shows a name and the active flag; no e-mail address and no login subject.
GRANT SELECT (display_name), UPDATE (is_active) ON app.users TO lease_authz_definer;
CREATE POLICY users_authz_update ON app.users
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER') AND NOT is_service)
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER') AND NOT is_service);

-- ================================================================ functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- ------------------------------------------------------------------ confirmation (OPEN-23)
-- City and number of a waiting contract, confirmed or corrected in one step. The audit row
-- holds the old and the new value of both.
CREATE FUNCTION authz.confirm_contract(
    p_contract_id uuid, p_city_id uuid, p_contract_number text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.confirm';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_archived boolean;
    v_old_number text;
    v_number text := btrim(p_contract_number);
    v_suggested uuid;
    v_denied text := authz._authorize(c_action, 'contract:assign_city', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_city_id IS NULL OR v_number IS NULL
       OR char_length(v_number) NOT BETWEEN 1 AND 64
       OR v_number ~ '[[:cntrl:]]' OR v_number LIKE 'DOC-%' THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    SELECT c.city_id, c.archived, c.contract_number INTO v_current, v_archived, v_old_number
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and one that already has a city get the same answer.
    IF v_current IS DISTINCT FROM c_unassigned THEN
        RETURN authz._reject(c_action, 'not_unassigned', 'contract', p_contract_id::text);
    END IF;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
    END IF;
    -- The city row is locked until the end of the transaction, so the city cannot be switched
    -- off between this check and the write (F-104).
    PERFORM 1 FROM app.cities c WHERE c.id = p_city_id FOR SHARE;
    IF NOT EXISTS (SELECT 1 FROM app.cities c
                   WHERE c.id = p_city_id AND NOT c.is_system AND c.is_active) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'contract', p_contract_id::text);
    END IF;
    -- Any other contract, readable by the caller or not: the answer names none of them.
    IF EXISTS (SELECT 1 FROM app.contracts c
               WHERE c.contract_number = v_number AND c.id <> p_contract_id) THEN
        RETURN authz._reject(c_action, 'number_conflict', 'contract', p_contract_id::text);
    END IF;
    SELECT s.suggested_city_id INTO v_suggested
    FROM app.city_suggestions s
    WHERE s.contract_id = p_contract_id
    ORDER BY s.created_at DESC, s.id
    LIMIT 1;
    -- As in the queue: a suggestion of a city that is no longer active was not shown, so the
    -- audit row does not call the choice a confirmation or a correction of it.
    IF v_suggested IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM app.cities c WHERE c.id = v_suggested AND c.is_active) THEN
        v_suggested := NULL;
    END IF;
    BEGIN
        UPDATE app.contracts c
        SET city_id = p_city_id, contract_number = v_number,
            number_confirmed_at = now(), number_confirmed_by = v_actor
        WHERE c.id = p_contract_id;
    EXCEPTION WHEN unique_violation THEN
        -- Another transaction took the number between the check and the update.
        RETURN authz._reject(c_action, 'number_conflict', 'contract', p_contract_id::text);
    END;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'contract', p_contract_id::text,
        jsonb_build_object(
            'from_city_id', c_unassigned,
            'to_city_id', p_city_id,
            'suggestion', CASE WHEN v_suggested IS NULL THEN 'no_suggestion'
                               WHEN v_suggested = p_city_id THEN 'confirmed'
                               ELSE 'corrected' END,
            'from_number', v_old_number,
            'to_number', v_number));
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ derived status (OPEN-24)
-- True when a contract with a confirmed number renews this one. Answered only for a contract
-- the caller can read, and also when the caller cannot read the renewing contract: the answer
-- names nothing.
CREATE FUNCTION authz.is_renewed(p_contract_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT authz._can_read_contract(authz._actor(), p_contract_id)
       AND EXISTS (SELECT 1 FROM app.contracts n
                   WHERE n.renews_contract_id = p_contract_id
                     AND n.number_confirmed_at IS NOT NULL
                     AND NOT n.archived)
$$;

-- ------------------------------------------------------------------ cities
-- The city list with its spelling variants, for the two administration screens. No row for a
-- caller without one of the two permissions.
CREATE FUNCTION authz.list_cities() RETURNS TABLE (
    id uuid, code text, name text, name_ar text, is_system boolean, is_active boolean,
    variants text[]
)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT c.id, c.code, c.name, c.name_ar, c.is_system, c.is_active,
           COALESCE((SELECT array_agg(v.variant ORDER BY v.variant COLLATE "C")
                     FROM app.city_variants v WHERE v.city_id = c.id), '{}')
    FROM app.cities c
    WHERE authz._holds(authz._actor(), 'city:manage')
       OR authz._holds(authz._actor(), 'contract:assign_city')
    ORDER BY c.is_system DESC, c.code
$$;

-- authz.add_city (0007) with one change: two callers that add the same code or name together
-- both pass its check, and the second insert then failed with an error. It now gets the same
-- audited "duplicate" answer as a later caller. The route POST /admin/cities exposes this.
CREATE OR REPLACE FUNCTION authz.add_city(p_code text, p_name text, p_name_ar text) RETURNS text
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
    BEGIN
        -- is_system is never set here; the reserved row is the only system city.
        INSERT INTO app.cities (code, name, name_ar)
        VALUES (p_code, btrim(p_name), btrim(p_name_ar))
        RETURNING id INTO v_id;
    EXCEPTION WHEN unique_violation THEN
        RETURN authz._reject(c_action, 'duplicate', 'city', NULL);
    END;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'city', v_id::text, NULL);
    RETURN 'ok';
END
$$;

-- Names, the active flag and new spelling variants of a city. NULL leaves a value as it is.
-- Everything is checked before anything changes. Variants are only added (OPEN-5: no delete).
CREATE FUNCTION authz.update_city(
    p_city_id uuid, p_name text, p_name_ar text, p_is_active boolean, p_add_variants text[]
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'city.update';
    v_actor uuid;
    v_name text := btrim(p_name);
    v_name_ar text := btrim(p_name_ar);
    v_old app.cities%ROWTYPE;
    v_variants text[] := COALESCE(p_add_variants, '{}');
    v_detail jsonb := '{}';
    v_denied text := authz._authorize(c_action, 'city:manage', 'city', p_city_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_city_id IS NULL
       OR char_length(v_name) NOT BETWEEN 1 AND 100
       OR char_length(v_name_ar) NOT BETWEEN 1 AND 100
       OR cardinality(v_variants) > 50
       OR EXISTS (SELECT 1 FROM unnest(v_variants) AS t(variant)
                  WHERE t.variant IS NULL
                     OR char_length(btrim(t.variant)) NOT BETWEEN 1 AND 100
                     OR char_length(authz.normalize_city_name(t.variant)) NOT BETWEEN 1 AND 100) THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'city', p_city_id::text);
    END IF;
    SELECT * INTO v_old FROM app.cities c WHERE c.id = p_city_id AND NOT c.is_system FOR UPDATE;
    -- The reserved city is read-only; unknown and reserved get the same answer.
    IF NOT FOUND THEN
        RETURN authz._reject(c_action, 'invalid_city', 'city', p_city_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.cities c
               WHERE c.id <> p_city_id AND (c.name = v_name OR c.name_ar = v_name_ar))
       OR EXISTS (SELECT 1 FROM app.city_variants v
                  WHERE v.normalized IN (SELECT authz.normalize_city_name(t.variant)
                                         FROM unnest(v_variants) AS t(variant)))
       OR (SELECT count(DISTINCT authz.normalize_city_name(t.variant))
           FROM unnest(v_variants) AS t(variant)) <> cardinality(v_variants) THEN
        RETURN authz._reject(c_action, 'duplicate', 'city', p_city_id::text);
    END IF;
    IF v_name IS DISTINCT FROM v_old.name AND v_name IS NOT NULL THEN
        v_detail := v_detail || jsonb_build_object('from_name', v_old.name, 'to_name', v_name);
    END IF;
    IF v_name_ar IS DISTINCT FROM v_old.name_ar AND v_name_ar IS NOT NULL THEN
        v_detail := v_detail
            || jsonb_build_object('from_name_ar', v_old.name_ar, 'to_name_ar', v_name_ar);
    END IF;
    IF p_is_active IS DISTINCT FROM v_old.is_active AND p_is_active IS NOT NULL THEN
        v_detail := v_detail
            || jsonb_build_object('from_is_active', v_old.is_active, 'to_is_active', p_is_active);
    END IF;
    IF cardinality(v_variants) > 0 THEN
        v_detail := v_detail || jsonb_build_object('variants_added', cardinality(v_variants));
    END IF;
    -- Nothing to change is not an error and leaves no audit row.
    IF v_detail = '{}'::jsonb THEN
        RETURN 'ok';
    END IF;
    BEGIN
        UPDATE app.cities c
        SET name = COALESCE(v_name, c.name),
            name_ar = COALESCE(v_name_ar, c.name_ar),
            is_active = COALESCE(p_is_active, c.is_active)
        WHERE c.id = p_city_id;
        INSERT INTO app.city_variants (city_id, variant, normalized)
        SELECT p_city_id, btrim(t.variant), authz.normalize_city_name(t.variant)
        FROM unnest(v_variants) AS t(variant);
    EXCEPTION WHEN unique_violation THEN
        -- Another transaction took the name or a variant between the check and the writes;
        -- both writes of this block are undone.
        RETURN authz._reject(c_action, 'duplicate', 'city', p_city_id::text);
    END;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'city', p_city_id::text, v_detail);
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ users (ADR-0012)
-- The people who can sign in, with their cities and role names. Service principals are not
-- listed. No row for a caller without one of the two permissions.
CREATE FUNCTION authz.list_users() RETURNS TABLE (
    id uuid, display_name text, is_active boolean, city_ids uuid[], roles text[]
)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id, u.display_name, u.is_active,
           COALESCE((SELECT array_agg(uc.city_id ORDER BY uc.city_id)
                     FROM app.user_cities uc WHERE uc.user_id = u.id), '{}'),
           COALESCE((SELECT array_agg(r.name ORDER BY r.name COLLATE "C")
                     FROM app.user_roles ur JOIN app.roles r ON r.id = ur.role_id
                     WHERE ur.user_id = u.id), '{}')
    FROM app.users u
    WHERE NOT u.is_service
      AND (authz._holds(authz._actor(), 'user:manage')
           OR authz._holds(authz._actor(), 'user:manage_cities'))
    ORDER BY u.display_name COLLATE "C", u.id
$$;

-- The active flag (user:manage) and the full set of cities (user:manage_cities) of another
-- person. NULL leaves a value as it is. Everything is checked before anything changes; the
-- cities change through grant_city and revoke_city, which write their own audit rows. No user
-- is created here.
-- authz.revoke_role (0015) with one change: it takes the manager lock (class 5024) before its
-- last-manager check, as authz.update_user does for a deactivation, so two managers cannot
-- remove each other's access in overlapping transactions (review of #21).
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
    -- Every change that can take user management away from someone runs under one lock, taken
    -- before any row lock (one order, no deadlock). Under it the actor is checked again (another
    -- manager may have deactivated them meanwhile) and the count below sees committed changes.
    PERFORM pg_advisory_xact_lock(5024, 1);
    v_denied := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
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

CREATE FUNCTION authz.update_user(
    p_user_id uuid, p_is_active boolean, p_city_ids uuid[]
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'user.update';
    v_actor uuid := authz._actor();
    v_denied text;
    v_was_active boolean;
    v_city uuid;
BEGIN
    IF v_actor IS NULL THEN
        RETURN authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
    END IF;
    IF p_is_active IS NOT NULL OR p_city_ids IS NULL THEN
        v_denied := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
        IF v_denied IS NOT NULL THEN
            RETURN v_denied;
        END IF;
    END IF;
    IF p_city_ids IS NOT NULL THEN
        v_denied := authz._authorize(c_action, 'user:manage_cities', 'user', p_user_id::text);
        IF v_denied IS NOT NULL THEN
            RETURN v_denied;
        END IF;
    END IF;
    IF p_user_id IS NULL OR (p_is_active IS NULL AND p_city_ids IS NULL)
       OR cardinality(p_city_ids) > 200
       OR EXISTS (SELECT 1 FROM unnest(p_city_ids) AS t(city_id) WHERE t.city_id IS NULL)
       OR (SELECT count(DISTINCT t.city_id) FROM unnest(p_city_ids) AS t(city_id))
          <> cardinality(p_city_ids) THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    -- An unknown user and a service principal get the same answer.
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    -- A deactivation can take user management away: it runs under the manager lock (as
    -- authz.revoke_role), taken before any row lock. Under it the actor is checked again, and at
    -- least one other active person must still be able to manage users afterwards.
    IF p_is_active IS FALSE THEN
        PERFORM pg_advisory_xact_lock(5024, 1);
        v_denied := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
        IF v_denied IS NOT NULL THEN
            RETURN v_denied;
        END IF;
        IF NOT EXISTS (
            SELECT 1
            FROM app.users u
            JOIN app.user_roles ur       ON ur.user_id = u.id
            JOIN app.role_permissions rp ON rp.role_id = ur.role_id
            JOIN app.permissions p       ON p.id = rp.permission_id
            WHERE u.is_active AND NOT u.is_service AND p.code = 'user:manage'
              AND u.id <> p_user_id
        ) THEN
            RETURN authz._reject(c_action, 'last_manager', 'user', p_user_id::text);
        END IF;
    END IF;
    -- NO KEY: two administrators who change each other must not deadlock on the foreign key
    -- check of their audit rows; changes of one user are still serialized.
    SELECT u.is_active INTO v_was_active
    FROM app.users u WHERE u.id = p_user_id FOR NO KEY UPDATE;
    -- The named cities are locked (in a fixed order) until the end of the transaction, so none
    -- is switched off between this check and the grants below (F-104).
    PERFORM 1 FROM app.cities c WHERE c.id = ANY(p_city_ids) ORDER BY c.id FOR SHARE;
    -- A city must exist and not be the reserved one; a city the user does not hold yet must
    -- also be active.
    IF EXISTS (
        SELECT 1 FROM unnest(p_city_ids) AS t(city_id)
        WHERE NOT EXISTS (
            SELECT 1 FROM app.cities c
            WHERE c.id = t.city_id AND NOT c.is_system
              AND (c.is_active OR EXISTS (SELECT 1 FROM app.user_cities uc
                                          WHERE uc.user_id = p_user_id AND uc.city_id = c.id)))
    ) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'user', p_user_id::text);
    END IF;
    IF p_is_active IS NOT NULL AND p_is_active <> v_was_active THEN
        UPDATE app.users u SET is_active = p_is_active WHERE u.id = p_user_id;
        -- Deactivation ends every session of the user in this transaction, so a cookie issued
        -- before it stays invalid even after a later reactivation.
        IF p_is_active IS FALSE THEN
            DELETE FROM app.sessions s WHERE s.user_id = p_user_id;
        END IF;
        PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', p_user_id::text,
            jsonb_build_object('from_is_active', v_was_active, 'to_is_active', p_is_active));
    END IF;
    IF p_city_ids IS NOT NULL THEN
        FOR v_city IN
            SELECT uc.city_id FROM app.user_cities uc
            WHERE uc.user_id = p_user_id AND uc.city_id <> ALL (p_city_ids)
            ORDER BY uc.city_id
        LOOP
            IF authz.revoke_city(p_user_id, v_city) <> 'ok' THEN
                RAISE EXCEPTION 'a checked revoke was refused' USING ERRCODE = 'P0001';
            END IF;
        END LOOP;
        FOR v_city IN
            SELECT t.city_id FROM unnest(p_city_ids) AS t(city_id)
            WHERE NOT EXISTS (SELECT 1 FROM app.user_cities uc
                              WHERE uc.user_id = p_user_id AND uc.city_id = t.city_id)
            ORDER BY t.city_id
        LOOP
            IF authz.grant_city(p_user_id, v_city) <> 'ok' THEN
                RAISE EXCEPTION 'a checked grant was refused' USING ERRCODE = 'P0001';
            END IF;
        END LOOP;
    END IF;
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ inactive cities (F-104)
-- Decided by the project lead (HANDOFF section 4): an inactive city gets no new contract, no
-- suggestion and no new user grant. Its contracts stay readable for the users who hold it, and
-- an administrator can move them to another city. authz.confirm_contract and authz.update_user
-- (below and above) follow the rule already; these three older functions (0015) are restated
-- with one change each: the target city must be active. The answer stays `invalid_city`.
-- authz.assign_contract_city also refuses a contract whose number is not confirmed
-- (`number_not_confirmed`): that contract goes through authz.confirm_contract.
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
    -- The city row is locked until the end of the transaction, so the city cannot be switched
    -- off between this check and the write (F-104).
    PERFORM 1 FROM app.cities c WHERE c.id = p_city_id FOR SHARE;
    IF NOT EXISTS (SELECT 1 FROM app.cities c
                   WHERE c.id = p_city_id AND NOT c.is_system AND c.is_active) THEN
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

CREATE OR REPLACE FUNCTION authz.assign_contract_city(p_contract_id uuid, p_city_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.assign_city';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_archived boolean;
    v_confirmed timestamptz;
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
    SELECT c.city_id, c.archived, c.number_confirmed_at INTO v_current, v_archived, v_confirmed
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and one that already has a city get the same answer.
    IF v_current IS DISTINCT FROM c_unassigned THEN
        RETURN authz._reject(c_action, 'not_unassigned', 'contract', p_contract_id::text);
    END IF;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
    END IF;
    -- The city row is locked until the end of the transaction, so the city cannot be switched
    -- off between this check and the write (F-104).
    PERFORM 1 FROM app.cities c WHERE c.id = p_city_id FOR SHARE;
    IF NOT EXISTS (SELECT 1 FROM app.cities c
                   WHERE c.id = p_city_id AND NOT c.is_system AND c.is_active) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'contract', p_contract_id::text);
    END IF;
    -- A contract whose number is not confirmed leaves the confirmation queue only through
    -- authz.confirm_contract, which sets the city and the number together (review of #21).
    IF v_confirmed IS NULL THEN
        RETURN authz._reject(c_action, 'number_not_confirmed', 'contract', p_contract_id::text);
    END IF;
    SELECT s.suggested_city_id INTO v_suggested
    FROM app.city_suggestions s
    WHERE s.contract_id = p_contract_id
    ORDER BY s.created_at DESC, s.id
    LIMIT 1;
    -- As in the queue: a suggestion of a city that is no longer active was not shown, so the
    -- audit row does not call the choice a confirmation or a correction of it.
    IF v_suggested IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM app.cities c WHERE c.id = v_suggested AND c.is_active) THEN
        v_suggested := NULL;
    END IF;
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
    -- The city row is locked until the end of the transaction, so the city cannot be switched
    -- off between this check and the write (F-104).
    PERFORM 1 FROM app.cities c WHERE c.id = p_target_city_id FOR SHARE;
    IF NOT EXISTS (SELECT 1 FROM app.cities c
                   WHERE c.id = p_target_city_id AND NOT c.is_system AND c.is_active) THEN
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

-- ------------------------------------------------------------------ privileges
REVOKE ALL ON FUNCTION
    authz.confirm_contract(uuid, uuid, text),
    authz.is_renewed(uuid),
    authz.list_cities(),
    authz.update_city(uuid, text, text, boolean, text[]),
    authz.list_users(),
    authz.update_user(uuid, boolean, uuid[])
FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
    authz.confirm_contract(uuid, uuid, text),
    authz.is_renewed(uuid),
    authz.list_cities(),
    authz.update_city(uuid, text, text, boolean, text[]),
    authz.list_users(),
    authz.update_user(uuid, boolean, uuid[])
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
