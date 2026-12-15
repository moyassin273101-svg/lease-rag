-- 0014 — grants and RLS policies of Phase 3b.
-- Design and the list of approved predicates: docs/design/phase3b-plan.md sections 6 and 7.
-- The catalog test (T3) compares every policy below with that list; the snapshot test (T14)
-- pins every grant. A change here needs a security review (database-security.md section 12).
--
-- Reading guide (in addition to 0006):
--   ARCHIVE_AWARE_SELECT  rows of an archived contract are hidden from city users and from the
--       assignment queue; read_all holders see everything; contract:archive holders also see
--       archived rows. SELECT policies only.
--   JOB_SCOPED            the loader (lease_ingest_rw, acting as the service principal) reaches a
--       contract and its derived rows only while a RUNNING job with a live lease exists for that
--       contract. It does not look at city_id. The same expression is used in WITH CHECK.
-- No USING (true), no WITH CHECK (true), no DELETE policy on contract data.

GRANT USAGE ON SCHEMA app TO lease_ingest_rw, lease_ingest_definer, lease_bootstrap_definer;
GRANT USAGE ON SCHEMA authz TO lease_bootstrap_x;
GRANT USAGE ON SCHEMA ingest TO lease_ingest_rw, lease_ingest_definer;

-- ================================================================ changed lease_app_rw policies
ALTER POLICY contracts_app_select ON app.contracts
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));

ALTER POLICY contract_pages_app_select ON app.contract_pages
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));

ALTER POLICY city_suggestions_app_select ON app.city_suggestions
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));

-- The reserved-city guard moved to the trigger contracts_never_back_to_unassigned (0009), which
-- holds for every role; a policy cannot compare with the old row, and its WITH CHECK refused
-- archiving a contract that is still unassigned.
ALTER POLICY contracts_authz_update ON app.contracts
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ================================================================ lease_authz_definer additions
GRANT SELECT (is_service) ON app.users TO lease_authz_definer;
GRANT UPDATE (archived, archived_at, archived_by) ON app.contracts TO lease_authz_definer;

-- ================================================================ RBAC lookups of the loader
-- The loader's HOLDS('contract:ingest') reads these with its own rights; own rows only.
GRANT SELECT (id, is_active) ON app.users TO lease_ingest_rw;
CREATE POLICY users_loader_select ON app.users
    FOR SELECT TO lease_ingest_rw
    USING (id = NULLIF(current_setting('app.user_id', true), '')::uuid);
GRANT SELECT (user_id, role_id) ON app.user_roles TO lease_ingest_rw;
CREATE POLICY user_roles_loader_select ON app.user_roles
    FOR SELECT TO lease_ingest_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
GRANT SELECT ON app.role_permissions TO lease_ingest_rw;
CREATE POLICY role_permissions_loader_select ON app.role_permissions
    FOR SELECT TO lease_ingest_rw
    USING (role_id IN (SELECT ur.role_id FROM app.user_roles ur WHERE ur.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid));
GRANT SELECT (id, code) ON app.permissions TO lease_ingest_rw;
CREATE POLICY permissions_loader_select ON app.permissions
    FOR SELECT TO lease_ingest_rw
    USING (id IN (SELECT rp.permission_id FROM app.role_permissions rp));

-- ================================================================ app.contracts (loader)
GRANT SELECT (id, city_id, archived) ON app.contracts TO lease_ingest_rw;
CREATE POLICY contracts_loader_select ON app.contracts
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contracts.id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ app.ingestion_jobs
GRANT SELECT ON app.ingestion_jobs TO lease_ingest_rw;
GRANT SELECT, INSERT ON app.ingestion_jobs TO lease_authz_definer;
GRANT SELECT, UPDATE (status, attempts, available_at, claimed_by, lease_expires_at, last_error_class, updated_at)
    ON app.ingestion_jobs TO lease_ingest_definer;
CREATE POLICY ingestion_jobs_loader_select ON app.ingestion_jobs
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND status IN ('queued', 'running'));
CREATE POLICY ingestion_jobs_authz_select ON app.ingestion_jobs
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY ingestion_jobs_authz_insert ON app.ingestion_jobs
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY ingestion_jobs_ingestfn_select ON app.ingestion_jobs
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER'));
CREATE POLICY ingestion_jobs_ingestfn_update ON app.ingestion_jobs
    FOR UPDATE TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER'));

-- ================================================================ app.contract_documents
GRANT SELECT ON app.contract_documents TO lease_app_rw;
GRANT SELECT, UPDATE (page_count) ON app.contract_documents TO lease_ingest_rw;
GRANT SELECT ON app.contract_documents TO lease_authz_definer;
CREATE POLICY contract_documents_app_select ON app.contract_documents
    FOR SELECT TO lease_app_rw
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));
CREATE POLICY contract_documents_loader_select ON app.contract_documents
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_documents.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY contract_documents_loader_update ON app.contract_documents
    FOR UPDATE TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_documents.contract_id AND j.status = 'running' AND j.lease_expires_at > now()))
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_documents.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY contract_documents_authz_select ON app.contract_documents
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ================================================================ app.contract_pages (loader)
GRANT SELECT, INSERT ON app.contract_pages TO lease_ingest_rw;
CREATE POLICY contract_pages_loader_select ON app.contract_pages
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_pages.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY contract_pages_loader_insert ON app.contract_pages
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_pages.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ app.city_suggestions (loader)
GRANT SELECT, INSERT ON app.city_suggestions TO lease_ingest_rw;
CREATE POLICY city_suggestions_loader_select ON app.city_suggestions
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = city_suggestions.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY city_suggestions_loader_insert ON app.city_suggestions
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = city_suggestions.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ app.extraction_runs (loader)
GRANT SELECT, INSERT, UPDATE (status, error_class, finished_at) ON app.extraction_runs TO lease_ingest_rw;
CREATE POLICY extraction_runs_loader_select ON app.extraction_runs
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = extraction_runs.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY extraction_runs_loader_insert ON app.extraction_runs
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = extraction_runs.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY extraction_runs_loader_update ON app.extraction_runs
    FOR UPDATE TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = extraction_runs.contract_id AND j.status = 'running' AND j.lease_expires_at > now()))
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = extraction_runs.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ app.contract_fields
GRANT SELECT ON app.contract_fields TO lease_app_rw;
GRANT SELECT ON app.contract_fields TO lease_ingest_rw;
-- Not verified_by / verified_at: the loader cannot mark an OCR value as verified by a person.
GRANT INSERT (id, contract_id, city_id, archived, document_id, extraction_run_id, field_name,
              value_text, page_number, char_start, char_end, confidence, source, verified, created_at)
    ON app.contract_fields TO lease_ingest_rw;
CREATE POLICY contract_fields_app_select ON app.contract_fields
    FOR SELECT TO lease_app_rw
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));
CREATE POLICY contract_fields_loader_select ON app.contract_fields
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_fields.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY contract_fields_loader_insert ON app.contract_fields
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_fields.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ app.contract_chunks
GRANT SELECT ON app.contract_chunks TO lease_app_rw;
GRANT SELECT, INSERT ON app.contract_chunks TO lease_ingest_rw;
CREATE POLICY contract_chunks_app_select ON app.contract_chunks
    FOR SELECT TO lease_app_rw
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));
CREATE POLICY contract_chunks_loader_select ON app.contract_chunks
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_chunks.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY contract_chunks_loader_insert ON app.contract_chunks
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_chunks.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ app.audit_log
GRANT INSERT ON app.audit_log TO lease_ingest_rw, lease_ingest_definer, lease_bootstrap_definer;
CREATE POLICY audit_log_loader_insert ON app.audit_log
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (actor_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY audit_log_ingestfn_insert ON app.audit_log
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER') AND actor_user_id IS NULL);
CREATE POLICY audit_log_bootstrap_insert ON app.audit_log
    FOR INSERT TO lease_bootstrap_definer
    WITH CHECK (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER') AND actor_user_id IS NULL);

-- ================================================================ bootstrap definer (0017)
GRANT SELECT (id, email, is_active, is_service), INSERT (external_subject, email, display_name),
      UPDATE (is_active) ON app.users TO lease_bootstrap_definer;
CREATE POLICY users_bootstrap_select ON app.users
    FOR SELECT TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY users_bootstrap_insert ON app.users
    FOR INSERT TO lease_bootstrap_definer
    WITH CHECK (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY users_bootstrap_update ON app.users
    FOR UPDATE TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
GRANT SELECT, INSERT, DELETE ON app.user_roles TO lease_bootstrap_definer;
CREATE POLICY user_roles_bootstrap_select ON app.user_roles
    FOR SELECT TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY user_roles_bootstrap_insert ON app.user_roles
    FOR INSERT TO lease_bootstrap_definer
    WITH CHECK (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY user_roles_bootstrap_delete ON app.user_roles
    FOR DELETE TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
GRANT SELECT ON app.roles, app.role_permissions, app.permissions TO lease_bootstrap_definer;
CREATE POLICY roles_bootstrap_select ON app.roles
    FOR SELECT TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY role_permissions_bootstrap_select ON app.role_permissions
    FOR SELECT TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
CREATE POLICY permissions_bootstrap_select ON app.permissions
    FOR SELECT TO lease_bootstrap_definer
    USING (pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER'));
