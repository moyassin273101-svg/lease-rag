-- 0032 — user import from the employee sheet (feat/user-import, ADR-0015).
--
-- One function, authz.import_users, called by the admin CLI as lease_app with the named
-- administrator as the transaction's actor. It checks user:manage and user:manage_cities, then
-- validates EVERY row before it writes anything: one bad row and nothing changes. Existing users
-- (external subject 'pw:<employee number>') are updated: name, role (administrator or
-- city_reader) and cities; a password is set only for a new user, or for every row with
-- p_reset_password. The application hashes the temporary passwords (argon2id); only the PHC
-- string reaches this function. One audit row: the actor and the counts, never a name, a login
-- name or a password. A user who holds a reserved role (reader_all, ingestion_service) is never
-- changed: that row is refused (reserved_role). Nothing is dropped and no row is deleted except role and city grants the
-- sheet no longer gives, and the sessions of a user whose password is reset.

-- The function inserts users and updates their names (it already updates is_active, 0024).
GRANT INSERT (external_subject, email, display_name), UPDATE (display_name)
    ON app.users TO lease_authz_definer;
CREATE POLICY users_authz_insert ON app.users
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- The active, non-reserved city an Arabic name (or a recorded variant) names; NULL otherwise.
-- NULL also when the name fits more than one city (two names that differ only in what the
-- normalization folds): an ambiguous name is refused as unknown, never resolved by chance.
CREATE FUNCTION authz._import_city(p_name text) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT CASE WHEN count(*) = 1 THEN (array_agg(c.id))[1] END
    FROM app.cities c
    WHERE c.is_active AND NOT c.is_system
      AND (authz.normalize_city_name(c.name_ar) = authz.normalize_city_name(p_name)
           OR EXISTS (SELECT 1 FROM app.city_variants v
                      WHERE v.city_id = c.id
                        AND v.normalized = authz.normalize_city_name(p_name)))
$$;

-- p_rows: a JSON array of {"employee_number", "name", "role" ("admin"|"user"),
-- "all_cities" (boolean: every city active now), "cities" (Arabic names), "hash" (argon2id)}.
-- Returns {"result": "ok", "created": n, "updated": n, "passwords": [employee numbers]} or
-- {"result": "rejected:<reason>" | "denied:<reason>", "row": <1-based row or null>}.
CREATE FUNCTION authz.import_users(p_rows jsonb, p_reset_password boolean) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'user.import';
    v_actor uuid := authz._actor();
    v_denied text;
    v_row jsonb;
    v_index int := 0;
    v_number text;
    v_name text;
    v_role text;
    v_hash text;
    v_city text;
    v_city_id uuid;
    v_city_ids uuid[];
    v_user uuid;
    v_new boolean;
    v_seen text[] := '{}';
    v_admin_role uuid;
    v_reader_role uuid;
    v_want uuid;
    v_other uuid;
    v_created int := 0;
    v_updated int := 0;
    v_passwords text[] := '{}';
    v_constraint text;
BEGIN
    v_denied := authz._authorize(c_action, 'user:manage', 'user', NULL);
    IF v_denied IS NOT NULL THEN
        RETURN jsonb_build_object('result', v_denied, 'row', NULL);
    END IF;
    v_denied := authz._authorize(c_action, 'user:manage_cities', 'user', NULL);
    IF v_denied IS NOT NULL THEN
        RETURN jsonb_build_object('result', v_denied, 'row', NULL);
    END IF;
    IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array'
       OR jsonb_array_length(p_rows) NOT BETWEEN 1 AND 1000 OR p_reset_password IS NULL THEN
        RETURN jsonb_build_object(
            'result', authz._reject(c_action, 'invalid_argument', 'user', NULL), 'row', NULL);
    END IF;
    -- Role changes can take user management away: the manager lock, as authz.update_user.
    PERFORM pg_advisory_xact_lock(5024, 1);
    -- Under the lock the importer is checked again: another manager may have taken user
    -- management away from them while this call waited (as authz.revoke_role).
    v_denied := authz._authorize(c_action, 'user:manage', 'user', NULL);
    IF v_denied IS NOT NULL THEN
        RETURN jsonb_build_object('result', v_denied, 'row', NULL);
    END IF;
    v_denied := authz._authorize(c_action, 'user:manage_cities', 'user', NULL);
    IF v_denied IS NOT NULL THEN
        RETURN jsonb_build_object('result', v_denied, 'row', NULL);
    END IF;
    -- The lock of authz.bootstrap_grant_read_all (0017), always after the manager lock: a grant
    -- of reader_all is either committed before the reserved-role check below sees the user, or
    -- waits until this import has ended.
    PERFORM pg_advisory_xact_lock(7203114002);
    SELECT r.id INTO v_admin_role FROM app.roles r WHERE r.name = 'administrator';
    SELECT r.id INTO v_reader_role FROM app.roles r WHERE r.name = 'city_reader';
    -- Active cities are locked until the end of the transaction, so none is switched off
    -- between the check and the grants (as F-104).
    PERFORM 1 FROM app.cities c WHERE c.is_active ORDER BY c.id FOR SHARE;

    -- ---------------------------------------------------------- 1. validate every row
    FOR v_row IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
        v_index := v_index + 1;
        v_number := v_row ->> 'employee_number';
        v_name := btrim(v_row ->> 'name');
        v_role := v_row ->> 'role';
        v_hash := v_row ->> 'hash';
        IF jsonb_typeof(v_row) <> 'object'
           OR v_number IS NULL OR v_number !~ '^[a-z0-9_.-]{3,64}$'
           OR v_name IS NULL OR char_length(v_name) NOT BETWEEN 1 AND 200
           OR v_hash IS NULL OR v_hash NOT LIKE '$argon2id$%' OR char_length(v_hash) > 512
           OR jsonb_typeof(v_row -> 'all_cities') IS DISTINCT FROM 'boolean'
           OR jsonb_typeof(v_row -> 'cities') IS DISTINCT FROM 'array'
           OR jsonb_array_length(v_row -> 'cities') > 200 THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'invalid_row', 'user', NULL), 'row', v_index);
        END IF;
        IF v_role IS NULL OR v_role NOT IN ('admin', 'user') THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'invalid_role', 'user', NULL), 'row', v_index);
        END IF;
        -- As authz.grant_role (0015): nobody gives a role that holds a permission they do not
        -- hold themselves. Holding user:manage and user:manage_cities alone creates no
        -- administrator.
        IF EXISTS (SELECT 1 FROM app.role_permissions rp
                   JOIN app.permissions p ON p.id = rp.permission_id
                   WHERE rp.role_id = CASE v_role WHEN 'admin' THEN v_admin_role
                                                  ELSE v_reader_role END
                     AND NOT authz._holds(v_actor, p.code)) THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'exceeds_actor', 'user', NULL), 'row', v_index);
        END IF;
        IF v_number = ANY (v_seen) THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'duplicate', 'user', NULL), 'row', v_index);
        END IF;
        v_seen := v_seen || v_number;
        IF (v_row -> 'all_cities')::boolean = (jsonb_array_length(v_row -> 'cities') > 0) THEN
            -- Either «الكل» or a list of cities, not both and not neither.
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'invalid_cities', 'user', NULL), 'row', v_index);
        END IF;
        FOR v_city IN SELECT value FROM jsonb_array_elements_text(v_row -> 'cities') LOOP
            IF authz._import_city(v_city) IS NULL THEN
                RETURN jsonb_build_object(
                    'result', authz._reject(c_action, 'unknown_city', 'user', NULL),
                    'row', v_index);
            END IF;
        END LOOP;
        SELECT u.id INTO v_user FROM app.users u WHERE u.external_subject = 'pw:' || v_number;
        -- A user holding a reserved role (contract:read_all or contract:ingest, e.g. reader_all
        -- or ingestion_service) is never changed by the import: the row is refused.
        IF v_user IS NOT NULL AND EXISTS (SELECT 1 FROM app.user_roles ur
                                          WHERE ur.user_id = v_user
                                            AND authz._is_reserved_role(ur.role_id)) THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'reserved_role', 'user', NULL), 'row', v_index);
        END IF;
        IF v_user IS NOT NULL AND NOT authz._is_person(v_user) THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'unknown_user', 'user', NULL), 'row', v_index);
        END IF;
        -- The importing administrator cannot take administration away from themselves, and
        -- cannot change their own cities (as authz.grant_city and authz.revoke_city: `self`).
        -- A grant of a city that is switched off is not counted: the sheet cannot name such a
        -- city, and the grant stays (F-104).
        IF v_user = v_actor THEN
            IF (v_row -> 'all_cities')::boolean THEN
                SELECT coalesce(array_agg(c.id), '{}') INTO v_city_ids
                FROM app.cities c WHERE c.is_active AND NOT c.is_system;
            ELSE
                SELECT coalesce(array_agg(DISTINCT authz._import_city(t.name)), '{}')
                INTO v_city_ids
                FROM jsonb_array_elements_text(v_row -> 'cities') AS t(name);
            END IF;
            IF v_role <> 'admin'
               OR EXISTS (SELECT 1 FROM app.user_cities uc
                          JOIN app.cities c ON c.id = uc.city_id AND c.is_active
                          WHERE uc.user_id = v_user AND uc.city_id <> ALL (v_city_ids))
               OR EXISTS (SELECT 1 FROM unnest(v_city_ids) AS t(city_id)
                          WHERE NOT EXISTS (SELECT 1 FROM app.user_cities uc
                                            WHERE uc.user_id = v_user
                                              AND uc.city_id = t.city_id)) THEN
                RETURN jsonb_build_object(
                    'result', authz._reject(c_action, 'self', 'user', NULL), 'row', v_index);
            END IF;
        END IF;
        IF EXISTS (SELECT 1 FROM app.user_credentials c
                   WHERE c.login_name = v_number AND c.user_id IS DISTINCT FROM v_user) THEN
            RETURN jsonb_build_object(
                'result', authz._reject(c_action, 'login_name_taken', 'user', NULL),
                'row', v_index);
        END IF;
    END LOOP;

    -- ---------------------------------------------------------- 2. apply every row
    -- One block: when the address of a new user is already held by another account (unique on
    -- lower(email), a column this function may not read), everything applied so far is undone
    -- and the import is refused with a reason, not a constraint error.
    v_index := 0;
    BEGIN
    FOR v_row IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
        v_index := v_index + 1;
        v_number := v_row ->> 'employee_number';
        v_name := btrim(v_row ->> 'name');
        v_role := v_row ->> 'role';
        v_hash := v_row ->> 'hash';
        SELECT u.id INTO v_user FROM app.users u
        WHERE u.external_subject = 'pw:' || v_number FOR NO KEY UPDATE;
        v_new := v_user IS NULL;
        IF v_new THEN
            INSERT INTO app.users (external_subject, email, display_name)
            VALUES ('pw:' || v_number, v_number || '@users.invalid', v_name)
            RETURNING id INTO v_user;
            v_created := v_created + 1;
        ELSE
            UPDATE app.users u SET display_name = v_name
            WHERE u.id = v_user AND u.display_name IS DISTINCT FROM v_name;
            v_updated := v_updated + 1;
        END IF;
        -- Exactly one of the two import roles. No other role is touched (a user holding a reserved
        -- role was refused in step 1).
        v_want := CASE v_role WHEN 'admin' THEN v_admin_role ELSE v_reader_role END;
        v_other := CASE v_role WHEN 'admin' THEN v_reader_role ELSE v_admin_role END;
        INSERT INTO app.user_roles (user_id, role_id, granted_by)
        VALUES (v_user, v_want, v_actor) ON CONFLICT DO NOTHING;
        DELETE FROM app.user_roles ur WHERE ur.user_id = v_user AND ur.role_id = v_other;
        -- The cities: «الكل» is every city active now (not cities added later).
        IF (v_row -> 'all_cities')::boolean THEN
            SELECT coalesce(array_agg(c.id), '{}') INTO v_city_ids
            FROM app.cities c WHERE c.is_active AND NOT c.is_system;
        ELSE
            SELECT coalesce(array_agg(DISTINCT authz._import_city(t.name)), '{}') INTO v_city_ids
            FROM jsonb_array_elements_text(v_row -> 'cities') AS t(name);
        END IF;
        -- The importer's own cities are never written: step 1 found them equal to the row, and
        -- another administrator may have changed them since (that change is not under the
        -- locks held here), so the sheet must not put the old ones back.
        -- A grant of a city that is switched off stays (F-104: its contracts stay readable to
        -- those who hold it); the sheet cannot name such a city.
        IF v_user IS DISTINCT FROM v_actor THEN
            DELETE FROM app.user_cities uc
            WHERE uc.user_id = v_user AND uc.city_id <> ALL (v_city_ids)
              AND EXISTS (SELECT 1 FROM app.cities c WHERE c.id = uc.city_id AND c.is_active);
            INSERT INTO app.user_cities (user_id, city_id, granted_by)
            SELECT v_user, t.city_id, v_actor FROM unnest(v_city_ids) AS t(city_id)
            ON CONFLICT DO NOTHING;
        END IF;
        -- A password for a new user, a user without one, or every row with p_reset_password.
        IF v_new OR p_reset_password
           OR NOT EXISTS (SELECT 1 FROM app.user_credentials c WHERE c.user_id = v_user) THEN
            INSERT INTO app.user_credentials AS c
                (user_id, login_name, password_hash, must_change, changed_at)
            VALUES (v_user, v_number, v_hash, true, now())
            ON CONFLICT (user_id) DO UPDATE
                SET login_name = EXCLUDED.login_name, password_hash = EXCLUDED.password_hash,
                    must_change = true, changed_at = now();
            DELETE FROM app.sessions s WHERE s.user_id = v_user;
            v_passwords := v_passwords || v_number;
        END IF;
    END LOOP;
    EXCEPTION WHEN unique_violation THEN
        GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
        IF v_constraint IS DISTINCT FROM 'users_email_lower_key' THEN
            RAISE;
        END IF;
        RETURN jsonb_build_object(
            'result', authz._reject(c_action, 'email_taken', 'user', NULL), 'row', v_index);
    END;

    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', NULL, jsonb_build_object(
        'rows', jsonb_array_length(p_rows), 'created', v_created, 'updated', v_updated,
        'passwords_set', cardinality(v_passwords), 'reset_password', p_reset_password));
    RETURN jsonb_build_object('result', 'ok', 'created', v_created, 'updated', v_updated,
                              'passwords', to_jsonb(v_passwords));
END
$$;

REVOKE ALL ON FUNCTION authz._import_city(text), authz.import_users(jsonb, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION authz.import_users(jsonb, boolean) TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
