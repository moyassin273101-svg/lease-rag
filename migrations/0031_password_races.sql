-- 0031 — P-18 follow-up: bind the password check to what is written (post-merge review of #37,
-- CodeRabbit CLI, two findings CWE-367).
--
-- 1. Login: a session is created only while the stored hash is still the one the application
--    verified. complete_password_login(uuid, text) locks the credential row (FOR UPDATE) and
--    compares the hash; the API creates the session in the SAME transaction, so a concurrent
--    password change or administrator reset waits for it and then ends that session too.
-- 2. Own change: change_own_password(text, text) writes only if the stored hash is still the
--    verified one, so a concurrent administrator reset is not overwritten by the old password.
--
-- The superseded one-argument functions stay (dropping them is destructive) but nobody may
-- execute them any more. Nothing is dropped and no row is deleted by this migration.

GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- After the application verified the password against p_verified_hash. Returns false when the
-- person is no longer an active person with that very hash. Audits auth.login (method password).
CREATE FUNCTION authz.complete_password_login(p_user_id uuid, p_verified_hash text)
    RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    PERFORM 1
    FROM app.user_credentials c
    WHERE c.user_id = p_user_id AND c.password_hash = p_verified_hash
    FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS (
        SELECT 1 FROM app.users u WHERE u.id = p_user_id AND u.is_active AND NOT u.is_service
    ) THEN
        RETURN false;
    END IF;
    PERFORM authz._audit(p_user_id, 'auth.login', 'ok', NULL, NULL, NULL,
                         jsonb_build_object('method', 'password'));
    RETURN true;
END
$$;

-- The actor replaces their own password. p_verified_hash is the hash the current password was
-- checked against; when it is no longer stored (an administrator reset it meanwhile) nothing is
-- written: 'rejected:password_changed'. must_change is cleared and every session of the actor
-- ends; the API then issues a new one.
CREATE FUNCTION authz.change_own_password(p_hash text, p_verified_hash text) RETURNS text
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
    IF p_hash IS NULL OR p_hash NOT LIKE '$argon2id$%' OR char_length(p_hash) > 512
       OR p_verified_hash IS NULL THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'user', v_actor::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM app.user_credentials c WHERE c.user_id = v_actor) THEN
        RETURN authz._reject(c_action, 'no_password', 'user', v_actor::text);
    END IF;
    UPDATE app.user_credentials c
    SET password_hash = p_hash, must_change = false, changed_at = now()
    WHERE c.user_id = v_actor AND c.password_hash = p_verified_hash;
    IF NOT FOUND THEN
        RETURN authz._reject(c_action, 'password_changed', 'user', v_actor::text);
    END IF;
    DELETE FROM app.sessions s WHERE s.user_id = v_actor;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'user', v_actor::text, NULL);
    RETURN 'ok';
END
$$;

REVOKE ALL ON FUNCTION
    authz.complete_password_login(uuid, text),
    authz.change_own_password(text, text)
FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    authz.complete_password_login(uuid, text),
    authz.change_own_password(text, text)
TO lease_app_rw;
-- The superseded forms: kept, but no longer callable by the runtime.
REVOKE EXECUTE ON FUNCTION
    authz.complete_password_login(uuid),
    authz.change_own_password(text)
FROM lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
