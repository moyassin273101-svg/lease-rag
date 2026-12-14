-- 0006 — schema usage, table grants, and every RLS policy.
-- Design and the list of approved predicates: docs/design/phase3a-plan.md sections 4 and 7.
-- The catalog test (T3) compares every policy below with that list; the snapshot test (T14)
-- pins every grant. A change here needs a security review (database-security.md section 12).
--
-- Reading guide:
--   NULLIF(current_setting('app.user_id', true), '')::uuid
--       the current user, set by the API with set_config('app.user_id', $1, true) inside the
--       request transaction. Unset or empty -> NULL -> no row matches.
--   pg_has_role(session_user, '<group>', 'MEMBER')
--       used only in policies of the SECURITY DEFINER owner roles: the session's login role
--       must belong to the group the function set was written for.
-- One policy per command and per role. No USING (true), no WITH CHECK (true), no policy for
-- the table owner, no policy for a command the role is not granted.

GRANT USAGE ON SCHEMA app TO lease_app_rw, lease_authz_definer, lease_maint_definer;
GRANT USAGE ON SCHEMA authz TO lease_app_rw, lease_authz_definer;
GRANT USAGE ON SCHEMA maint TO lease_maint_x, lease_maint_definer;

-- ---------------------------------------------------------------- app.users
GRANT SELECT (id, display_name, is_active) ON app.users TO lease_app_rw;
GRANT SELECT (id, external_subject, is_active) ON app.users TO lease_authz_definer;
CREATE POLICY users_app_select ON app.users
    FOR SELECT TO lease_app_rw
    USING (id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY users_authz_select ON app.users
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.roles
GRANT SELECT ON app.roles TO lease_authz_definer;
CREATE POLICY roles_authz_select ON app.roles
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.permissions
GRANT SELECT (id, code) ON app.permissions TO lease_app_rw;
GRANT SELECT ON app.permissions TO lease_authz_definer;
CREATE POLICY permissions_app_select ON app.permissions
    FOR SELECT TO lease_app_rw
    USING (id IN (SELECT rp.permission_id FROM app.role_permissions rp));
CREATE POLICY permissions_authz_select ON app.permissions
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.role_permissions
GRANT SELECT ON app.role_permissions TO lease_app_rw;
GRANT SELECT ON app.role_permissions TO lease_authz_definer;
CREATE POLICY role_permissions_app_select ON app.role_permissions
    FOR SELECT TO lease_app_rw
    USING (role_id IN (SELECT ur.role_id FROM app.user_roles ur WHERE ur.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid));
CREATE POLICY role_permissions_authz_select ON app.role_permissions
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.user_roles
GRANT SELECT (user_id, role_id) ON app.user_roles TO lease_app_rw;
GRANT SELECT, INSERT, DELETE ON app.user_roles TO lease_authz_definer;
CREATE POLICY user_roles_app_select ON app.user_roles
    FOR SELECT TO lease_app_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY user_roles_authz_select ON app.user_roles
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY user_roles_authz_insert ON app.user_roles
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY user_roles_authz_delete ON app.user_roles
    FOR DELETE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.cities
GRANT SELECT (id, code, name, name_ar, is_system) ON app.cities TO lease_app_rw;
GRANT SELECT, INSERT ON app.cities TO lease_authz_definer;
CREATE POLICY cities_app_select ON app.cities
    FOR SELECT TO lease_app_rw
    USING (EXISTS (SELECT 1 FROM app.users u WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active));
CREATE POLICY cities_authz_select ON app.cities
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY cities_authz_insert ON app.cities
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER') AND NOT is_system);

-- ---------------------------------------------------------------- app.city_variants
GRANT SELECT, INSERT ON app.city_variants TO lease_authz_definer;
CREATE POLICY city_variants_authz_select ON app.city_variants
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY city_variants_authz_insert ON app.city_variants
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.user_cities
GRANT SELECT (user_id, city_id) ON app.user_cities TO lease_app_rw;
GRANT SELECT, INSERT, DELETE ON app.user_cities TO lease_authz_definer;
CREATE POLICY user_cities_app_select ON app.user_cities
    FOR SELECT TO lease_app_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY user_cities_authz_select ON app.user_cities
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY user_cities_authz_insert ON app.user_cities
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY user_cities_authz_delete ON app.user_cities
    FOR DELETE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.contracts
GRANT SELECT ON app.contracts TO lease_app_rw;
GRANT SELECT, UPDATE (city_id) ON app.contracts TO lease_authz_definer;
CREATE POLICY contracts_app_select ON app.contracts
    FOR SELECT TO lease_app_rw
    USING (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city')));
CREATE POLICY contracts_authz_select ON app.contracts
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY contracts_authz_update ON app.contracts
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER') AND city_id <> '00000000-0000-0000-0000-000000000001'::uuid);

-- ---------------------------------------------------------------- app.contract_pages
GRANT SELECT ON app.contract_pages TO lease_app_rw;
CREATE POLICY contract_pages_app_select ON app.contract_pages
    FOR SELECT TO lease_app_rw
    USING (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city')));

-- ---------------------------------------------------------------- app.city_suggestions
GRANT SELECT ON app.city_suggestions TO lease_app_rw;
GRANT SELECT ON app.city_suggestions TO lease_authz_definer;
CREATE POLICY city_suggestions_app_select ON app.city_suggestions
    FOR SELECT TO lease_app_rw
    USING (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city')));
CREATE POLICY city_suggestions_authz_select ON app.city_suggestions
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ---------------------------------------------------------------- app.audit_log
GRANT INSERT ON app.audit_log TO lease_app_rw;
GRANT INSERT ON app.audit_log TO lease_authz_definer;
GRANT INSERT ON app.audit_log TO lease_maint_definer;
CREATE POLICY audit_log_app_insert ON app.audit_log
    FOR INSERT TO lease_app_rw
    WITH CHECK (actor_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY audit_log_authz_insert ON app.audit_log
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY audit_log_maint_insert ON app.audit_log
    FOR INSERT TO lease_maint_definer
    WITH CHECK (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND actor_user_id IS NULL);

-- ---------------------------------------------------------------- app.sessions
GRANT SELECT, INSERT, UPDATE, DELETE ON app.sessions TO lease_authz_definer;
GRANT SELECT, DELETE ON app.sessions TO lease_maint_definer;
CREATE POLICY sessions_authz_select ON app.sessions
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY sessions_authz_insert ON app.sessions
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY sessions_authz_update ON app.sessions
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY sessions_authz_delete ON app.sessions
    FOR DELETE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY sessions_maint_select ON app.sessions
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND idle_expires_at <= now());
CREATE POLICY sessions_maint_delete ON app.sessions
    FOR DELETE TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND idle_expires_at <= now());

-- ---------------------------------------------------------------- app.auth_failures
GRANT SELECT, INSERT ON app.auth_failures TO lease_authz_definer;
GRANT SELECT, DELETE ON app.auth_failures TO lease_maint_definer;
CREATE POLICY auth_failures_authz_select ON app.auth_failures
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY auth_failures_authz_insert ON app.auth_failures
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY auth_failures_maint_select ON app.auth_failures
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND occurred_at < now() - interval '15 minutes');
CREATE POLICY auth_failures_maint_delete ON app.auth_failures
    FOR DELETE TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND occurred_at < now() - interval '15 minutes');

-- ---------------------------------------------------------------- app.rate_limit_state
GRANT SELECT, INSERT, UPDATE ON app.rate_limit_state TO lease_app_rw;
GRANT SELECT, DELETE ON app.rate_limit_state TO lease_maint_definer;
CREATE POLICY rate_limit_state_app_select ON app.rate_limit_state
    FOR SELECT TO lease_app_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY rate_limit_state_app_insert ON app.rate_limit_state
    FOR INSERT TO lease_app_rw
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY rate_limit_state_app_update ON app.rate_limit_state
    FOR UPDATE TO lease_app_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY rate_limit_state_maint_select ON app.rate_limit_state
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND updated_at < now() - interval '24 hours');
CREATE POLICY rate_limit_state_maint_delete ON app.rate_limit_state
    FOR DELETE TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND updated_at < now() - interval '24 hours');
