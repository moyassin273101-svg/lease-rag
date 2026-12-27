-- P-23, part 1 (OPEN-31; contract: docs/design/frontend-api-needs.md, "Contracts access and
-- upload"): the admin contracts table and the right to upload.
--
-- Additive: two permissions, one role, four functions. No table, no column, no policy, no
-- index; nothing is dropped and no earlier function is replaced. The uploads themselves
-- (app.uploads, quarantine, limits) come with the next migration.
--
--   1. contract:read_details: the full contracts table of the administration
--      (GET /api/admin/contracts). It widens no row access: the rows are still the ones RLS
--      shows the caller.
--   2. contract:upload: the right to upload. Checked by the API in this part only for the
--      target list (GET /api/contracts?scope=upload_target).
--   3. The role contract_uploader holds contract:upload and nothing else. It is not a reserved
--      role, so a holder of user:manage who holds contract:upload can give it and take it away
--      (authz.grant_role / authz.revoke_role; the rules "not more than the actor holds" and
--      "not the own account" are theirs and are not changed here).
--   4. The administrator role gets both permissions (OPEN-31, decided 2026-12-24).

-- ================================================================ permissions and role
SET LOCAL ROLE lease_db_owner;
ALTER TABLE app.permissions      NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.roles            NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions NO FORCE ROW LEVEL SECURITY;

INSERT INTO app.permissions (code, description) VALUES
    ('contract:read_details',
     'Read the full contracts table of the administration, within the contracts the user can read'),
    ('contract:upload',
     'Upload contract files into the cities the user may upload to');

INSERT INTO app.roles (id, name, description, is_system) VALUES
    ('00000000-0000-0000-0001-000000000005', 'contract_uploader',
     'Uploads contract files into the granted cities', true);

INSERT INTO app.role_permissions (role_id, permission_id)
SELECT v.role_id, p.id
FROM (VALUES
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:read_details'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:upload'),
    ('00000000-0000-0000-0001-000000000005'::uuid, 'contract:upload')
) AS v (role_id, code)
JOIN app.permissions p ON p.code = v.code;

ALTER TABLE app.permissions      FORCE ROW LEVEL SECURITY;
ALTER TABLE app.roles            FORCE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions FORCE ROW LEVEL SECURITY;

-- ================================================================ functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- The form in which the `q` of a contract list is compared, applied to both sides (the text
-- asked for and the stored contract number or showroom name), so the two cannot drift apart:
-- compatibility forms unified (NFKC), lower case, Arabic letter forms unified (alef with hamza,
-- madda or wasla -> alef; alef maksura and Persian yeh -> yeh; teh marbuta and heh goal ->
-- heh; Persian kaf -> kaf), Arabic-Indic and Persian digits -> 0-9, diacritics, tatweel,
-- zero-width and direction marks removed, single spaces. Letters are written as code points.
-- It reads no table and takes no decision.
CREATE FUNCTION authz.fold_search(p_text text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT btrim(regexp_replace(
        regexp_replace(
            translate(lower(normalize(coalesce(p_text, ''), NFKC)),
                      U&'\0623\0625\0622\0671\0649\06CC\0629\06C1\06A9'
                          || U&'\0660\0661\0662\0663\0664\0665\0666\0667\0668\0669'
                          || U&'\06F0\06F1\06F2\06F3\06F4\06F5\06F6\06F7\06F8\06F9',
                      U&'\0627\0627\0627\0627\064A\064A\0647\0647\0643'
                          || '0123456789' || '0123456789'),
            U&'[\064B-\065F\0670\06D6-\06ED\0640\200B-\200F\202A-\202E\2066-\2069\FEFF]',
            '', 'g'),
        '\s+', ' ', 'g'))
$$;

-- Who confirmed the number and the terms of the given contracts, for the admin table: the
-- user ID and the display name, nothing else of the user. The application role reads only its
-- own row of app.users, so the names come from here. A row only for a caller who holds
-- contract:read_details AND can read the contract (the rule of the contracts policy, checked
-- here because a definer function does not see through the caller's RLS): an unknown ID and a
-- contract out of the caller's scope both give no row. At most 100 contracts per call (one
-- page of the table); a longer list gives no row at all.
CREATE FUNCTION authz.contract_confirmers(p_contract_ids uuid[]) RETURNS TABLE (
    contract_id uuid,
    number_confirmed_by uuid, number_confirmed_by_name text,
    terms_confirmed_by uuid, terms_confirmed_by_name text
)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT c.id, n.id, n.display_name, t.id, t.display_name
    FROM app.contracts c
    LEFT JOIN app.users n ON n.id = c.number_confirmed_by
    LEFT JOIN app.users t ON t.id = c.terms_confirmed_by
    WHERE c.id = ANY (p_contract_ids)
      AND cardinality(p_contract_ids) <= 100
      AND authz._holds(authz._actor(), 'contract:read_details')
      AND authz._can_read_contract(authz._actor(), c.id)
$$;

-- The people who hold the contract_uploader role, for the user list: the `can_upload` of each
-- user. As authz.list_users: no row for a caller without one of the two permissions.
CREATE FUNCTION authz.list_uploaders() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ur.user_id
    FROM app.user_roles ur
    JOIN app.users u ON u.id = ur.user_id AND NOT u.is_service
    WHERE ur.role_id = '00000000-0000-0000-0001-000000000005'::uuid
      AND (authz._holds(authz._actor(), 'user:manage')
           OR authz._holds(authz._actor(), 'user:manage_cities'))
$$;

-- authz.update_user (0024) with one more value: whether the person may upload (the
-- contract_uploader role). NULL leaves it as it is, and the call is then exactly the one of
-- 0024. Everything is checked before anything changes:
--   * the right to upload needs user:manage, is never the actor's own, and is given only by an
--     actor who holds every permission of the role (the rule of authz.grant_role);
--   * then the active flag and the cities change as in 0024, with its checks and audit rows;
--   * then the role is given or taken through authz.grant_role / authz.revoke_role, which
--     write the audit row (role.grant / role.revoke with the role ID). A value the person
--     already has changes nothing and writes nothing.
-- Locks in the order of 0024: the manager lock first (authz.revoke_role and a deactivation
-- take it), then the user's row, so two changes of one person are serialized and two
-- administrators who change each other do not deadlock.
CREATE FUNCTION authz.update_user(
    p_user_id uuid, p_is_active boolean, p_city_ids uuid[], p_can_upload boolean
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'user.update';
    c_role CONSTANT uuid := '00000000-0000-0000-0001-000000000005';
    v_actor uuid := authz._actor();
    v_denied text;
    v_result text;
    v_holds boolean;
BEGIN
    IF p_can_upload IS NULL THEN
        RETURN authz.update_user(p_user_id, p_is_active, p_city_ids);
    END IF;
    v_denied := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    IF p_user_id IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    -- An unknown user and a service principal get the same answer.
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    IF p_is_active IS FALSE OR p_can_upload IS FALSE THEN
        PERFORM pg_advisory_xact_lock(5024, 1);
        v_denied := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
        IF v_denied IS NOT NULL THEN
            RETURN v_denied;
        END IF;
    END IF;
    PERFORM 1 FROM app.users u WHERE u.id = p_user_id FOR NO KEY UPDATE;
    v_holds := EXISTS (SELECT 1 FROM app.user_roles ur
                       WHERE ur.user_id = p_user_id AND ur.role_id = c_role);
    IF p_can_upload AND NOT v_holds AND EXISTS (
        SELECT 1
        FROM app.role_permissions rp
        JOIN app.permissions p ON p.id = rp.permission_id
        WHERE rp.role_id = c_role AND NOT authz._holds(v_actor, p.code)
    ) THEN
        RETURN authz._reject(c_action, 'exceeds_actor', 'user', p_user_id::text);
    END IF;
    IF p_is_active IS NOT NULL OR p_city_ids IS NOT NULL THEN
        v_result := authz.update_user(p_user_id, p_is_active, p_city_ids);
        IF v_result <> 'ok' THEN
            RETURN v_result;
        END IF;
    END IF;
    IF p_can_upload AND NOT v_holds THEN
        IF authz.grant_role(p_user_id, c_role) <> 'ok' THEN
            RAISE EXCEPTION 'a checked grant was refused' USING ERRCODE = 'P0001';
        END IF;
    ELSIF NOT p_can_upload AND v_holds THEN
        IF authz.revoke_role(p_user_id, c_role) <> 'ok' THEN
            RAISE EXCEPTION 'a checked revoke was refused' USING ERRCODE = 'P0001';
        END IF;
    END IF;
    RETURN 'ok';
END
$$;

-- ------------------------------------------------------------------ privileges
REVOKE ALL ON FUNCTION
    authz.fold_search(text),
    authz.contract_confirmers(uuid[]),
    authz.list_uploaders(),
    authz.update_user(uuid, boolean, uuid[], boolean)
FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
    authz.fold_search(text),
    authz.contract_confirmers(uuid[]),
    authz.list_uploaders(),
    authz.update_user(uuid, boolean, uuid[], boolean)
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
