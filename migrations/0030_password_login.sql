-- 0030 — interim username and password login (P-18, ADR-0012 addendum,
-- docs/design/p18-password-login-plan.md).
--
-- Credentials in a table of their own. No login role has a privilege on it: the authz functions
-- (lease_authz_definer) and one bootstrap function (lease_bootstrap_definer) reach it. The
-- password is hashed with argon2id in the application; the database stores the PHC string only.
-- Nothing is dropped and no row is deleted; users.external_subject is unchanged.

CREATE TABLE app.user_credentials (
    user_id       uuid        PRIMARY KEY REFERENCES app.users (id) ON DELETE CASCADE,
    login_name    text        NOT NULL CHECK (login_name ~ '^[a-z0-9_.-]{3,64}$'),
    -- An argon2id PHC string ("$argon2id$v=19$m=...,t=...,p=...$salt$hash").
    password_hash text        NOT NULL
        CHECK (password_hash LIKE '$argon2id$%' AND char_length(password_hash) <= 512),
    must_change   boolean     NOT NULL DEFAULT true,
    changed_at    timestamptz NOT NULL DEFAULT now()
);
-- The login lookup. login_name is lower case by its CHECK, so a plain unique index is exact.
CREATE UNIQUE INDEX user_credentials_login_name_key ON app.user_credentials (login_name);
ALTER TABLE app.user_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.user_credentials FORCE ROW LEVEL SECURITY;

-- The authz functions, called by the runtime group only (the pattern of app.sessions, 0006).
GRANT SELECT, INSERT, UPDATE ON app.user_credentials TO lease_authz_definer;
CREATE POLICY user_credentials_authz_select ON app.user_credentials
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY user_credentials_authz_insert ON app.user_credentials
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY user_credentials_authz_update ON app.user_credentials
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- The bootstrap function, called by the operator's lease_bootstrap only.
GRANT SELECT, INSERT, UPDATE ON app.user_credentials TO lease_bootstrap_definer;
CREATE POLICY user_credentials_bootstrap_select ON app.user_credentials
    FOR SELECT TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY user_credentials_bootstrap_insert ON app.user_credentials
    FOR INSERT TO lease_bootstrap_definer
    WITH CHECK (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY user_credentials_bootstrap_update ON app.user_credentials
    FOR UPDATE TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));

-- ================================================================ authz functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- The stored hash of an active person's login name, for the application to verify; no row for
-- an unknown, inactive or service user, or a user without a password (all the same to the
-- caller). Not audited: the outcome is recorded by complete_password_login or the failure count.
CREATE FUNCTION authz.password_credentials(p_login_name text)
    RETURNS TABLE (user_id uuid, password_hash text, must_change boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT c.user_id, c.password_hash, c.must_change
    FROM app.user_credentials c
    JOIN app.users u ON u.id = c.user_id
    WHERE c.login_name = p_login_name
      AND char_length(p_login_name) BETWEEN 3 AND 64
      AND u.is_active AND NOT u.is_service
$$;

-- After the application verified the password: the user is still an active person with a
-- password; the login is audited as auth.login. A session is then created by create_session.
CREATE FUNCTION authz.complete_password_login(p_user_id uuid) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM app.user_credentials c JOIN app.users u ON u.id = c.user_id
        WHERE c.user_id = p_user_id AND u.is_active AND NOT u.is_service
    ) THEN
        RETURN false;
    END IF;
    PERFORM authz._audit(p_user_id, 'auth.login', 'ok', NULL, NULL, NULL,
                         jsonb_build_object('method', 'password'));
    RETURN true;
END
$$;

-- A new hash with current parameters for the same password, written only if the stored hash is
-- still the one the application verified (no lost update of a concurrent change).
CREATE FUNCTION authz.rehash_password(p_user_id uuid, p_old_hash text, p_new_hash text)
    RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    UPDATE app.user_credentials c SET password_hash = p_new_hash
    WHERE c.user_id = p_user_id AND c.password_hash = p_old_hash;
    RETURN FOUND;
END
$$;

-- True while the user must replace a temporary password (the API then allows only /me, the
-- password change and logout).
CREATE FUNCTION authz.password_change_required(p_user_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT coalesce(
        (SELECT c.must_change FROM app.user_credentials c WHERE c.user_id = p_user_id), false)
$$;

-- The actor's own login name and hash (from the transaction context, never an argument), for
-- verifying the current password before a change. No row without a password.
CREATE FUNCTION authz.own_password_credentials()
    RETURNS TABLE (login_name text, password_hash text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT c.login_name, c.password_hash
    FROM app.user_credentials c
    WHERE c.user_id = authz._actor()
$$;

-- An administrator sets a temporary password (user:manage). The user must change it at the next
-- login, and every session of that user ends. The login name is never written to the audit log.
CREATE FUNCTION authz.set_password(p_user_id uuid, p_login_name text, p_hash text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'user.set_password';
    v_actor uuid;
    v_denied text := authz._authorize(c_action, 'user:manage', 'user', p_user_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_user_id IS NULL OR p_login_name IS NULL OR p_login_name !~ '^[a-z0-9_.-]{3,64}$'
       OR p_hash IS NULL OR p_hash NOT LIKE '$argon2id$%' OR char_length(p_hash) > 512 THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', NULL);
    END IF;
    IF p_user_id = v_actor THEN
        -- One's own password changes through change_own_password, with the current password.
        RETURN authz._reject(c_action, 'self', 'user', p_user_id::text);
    END IF;
    IF NOT authz._is_person(p_user_id) THEN
        RETURN authz._reject(c_action, 'unknown_user', 'user', p_user_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.user_credentials c
               WHERE c.login_name = p_login_name AND c.user_id <> p_user_id) THEN
        RETURN authz._reject(c_action, 'login_name_taken', 'user', p_user_id::text);
    END IF;
    INSERT INTO app.user_credentials AS c (user_id, login_name, password_hash, must_change, changed_at)
    VALUES (p_user_id, p_login_name, p_hash, true, now())
    ON CONFLICT (user_id) DO UPDATE
        SET login_name = EXCLUDED.login_name, password_hash = EXCLUDED.password_hash,
            must_change = true, changed_at = now();
    DELETE FROM app.sessions s WHERE s.user_id = p_user_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', p_user_id::text, NULL);
    RETURN 'ok';
END
$$;

-- The actor replaces their own password (after the application verified the current one).
-- must_change is cleared and every session of the actor ends; the API then issues a new one.
CREATE FUNCTION authz.change_own_password(p_hash text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'user.change_password';
    v_actor uuid := authz._actor();
BEGIN
    IF v_actor IS NULL THEN
        PERFORM authz._audit(NULL, c_action, 'denied', 'no_actor', 'user', NULL, NULL);
        RETURN 'denied:no_actor';
    END IF;
    IF p_hash IS NULL OR p_hash NOT LIKE '$argon2id$%' OR char_length(p_hash) > 512 THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', v_actor::text);
    END IF;
    UPDATE app.user_credentials c
    SET password_hash = p_hash, must_change = false, changed_at = now()
    WHERE c.user_id = v_actor;
    IF NOT FOUND THEN
        RETURN authz._reject(c_action, 'no_password', 'user', v_actor::text);
    END IF;
    DELETE FROM app.sessions s WHERE s.user_id = v_actor;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', v_actor::text, NULL);
    RETURN 'ok';
END
$$;

REVOKE ALL ON FUNCTION
    authz.password_credentials(text),
    authz.complete_password_login(uuid),
    authz.rehash_password(uuid, text, text),
    authz.password_change_required(uuid),
    authz.own_password_credentials(),
    authz.set_password(uuid, text, text),
    authz.change_own_password(text)
FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    authz.password_credentials(text),
    authz.complete_password_login(uuid),
    authz.rehash_password(uuid, text, text),
    authz.password_change_required(uuid),
    authz.own_password_credentials(),
    authz.set_password(uuid, text, text),
    authz.change_own_password(text)
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;

-- ================================================================ bootstrap function
GRANT CREATE ON SCHEMA authz TO lease_bootstrap_definer;
SET LOCAL ROLE lease_bootstrap_definer;

-- The operator sets a temporary password for the active administrator (the person who holds
-- user:manage), so the first login needs no development login. Audited without the login name.
CREATE FUNCTION authz.bootstrap_set_password(p_email text, p_login_name text, p_hash text)
    RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'bootstrap.set_password';
    v_email text := lower(btrim(p_email));
    v_user uuid;
BEGIN
    IF v_email IS NULL OR char_length(v_email) NOT BETWEEN 3 AND 320
       OR p_login_name IS NULL OR p_login_name !~ '^[a-z0-9_.-]{3,64}$'
       OR p_hash IS NULL OR p_hash NOT LIKE '$argon2id$%' OR char_length(p_hash) > 512 THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'invalid_argument', NULL, NULL);
        RETURN 'rejected:invalid_argument';
    END IF;
    SELECT u.id INTO v_user FROM app.users u WHERE lower(u.email) = v_email;
    IF v_user IS NULL OR NOT authz._bootstrap_is_administrator(v_user) THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'not_administrator', NULL, NULL);
        RETURN 'rejected:not_administrator';
    END IF;
    IF EXISTS (SELECT 1 FROM app.user_credentials c
               WHERE c.login_name = p_login_name AND c.user_id <> v_user) THEN
        PERFORM authz._bootstrap_audit(c_action, 'rejected', 'login_name_taken', v_user, NULL);
        RETURN 'rejected:login_name_taken';
    END IF;
    INSERT INTO app.user_credentials AS c (user_id, login_name, password_hash, must_change, changed_at)
    VALUES (v_user, p_login_name, p_hash, true, now())
    ON CONFLICT (user_id) DO UPDATE
        SET login_name = EXCLUDED.login_name, password_hash = EXCLUDED.password_hash,
            must_change = true, changed_at = now();
    PERFORM authz._bootstrap_audit(c_action, 'ok', NULL, v_user, NULL);
    RETURN 'ok';
END
$$;

REVOKE ALL ON FUNCTION authz.bootstrap_set_password(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION authz.bootstrap_set_password(text, text, text) TO lease_bootstrap_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_bootstrap_definer;
