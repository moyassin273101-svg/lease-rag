-- 0019 — the sync path's database side (ingest.enqueue_document) and the loader's city list.
-- Design: docs/design/phase4-plan.md sections 2 and 3; database-security.md section 4.
--
-- ingest.enqueue_document is the ONLY way a document enters the database and the only thing the
-- fetcher login (lease_fetch, group lease_fetch_x) can do there (T38). SECURITY DEFINER, owned by
-- lease_ingest_definer, pinned search_path, EXECUTE only for lease_fetch_x. It cannot set a city,
-- a contract number, a status, or any authorization data, and it returns a code, never contract
-- data. The definer's new privileges are usable only inside a call made by a member of
-- lease_fetch_x (policies below). No USING (true), no DELETE.
--
-- Reading guide:
--   VIA_FETCH   pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'): the row is reachable only
--       inside a function called by the fetcher login.
--   HOLDS('contract:ingest')  as in 0014, for the loader's read of the city list.

GRANT USAGE ON SCHEMA ingest TO lease_fetch_x;

-- ================================================================ definer privileges (fetch path)
GRANT SELECT (id, city_id, archived), INSERT (contract_number) ON app.contracts TO lease_ingest_definer;
CREATE POLICY contracts_fetchfn_select ON app.contracts
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'));
CREATE POLICY contracts_fetchfn_insert ON app.contracts
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'));

GRANT SELECT (id, contract_id, city_id, archived, version, source_item_id, content_sha256),
      INSERT (contract_id, city_id, archived, version, source_item_id, source_etag, source_path,
              source_modified_at, source_modified_by, content_sha256)
    ON app.contract_documents TO lease_ingest_definer;
CREATE POLICY contract_documents_fetchfn_select ON app.contract_documents
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'));
CREATE POLICY contract_documents_fetchfn_insert ON app.contract_documents
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'));

GRANT INSERT (contract_id, city_id, archived, document_id, content_sha256, kind, submitted_by)
    ON app.ingestion_jobs TO lease_ingest_definer;
CREATE POLICY ingestion_jobs_fetchfn_select ON app.ingestion_jobs
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'));
CREATE POLICY ingestion_jobs_fetchfn_insert ON app.ingestion_jobs
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER'));

CREATE POLICY audit_log_fetchfn_insert ON app.audit_log
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_fetch_x', 'MEMBER') AND actor_user_id IS NULL);

-- ================================================================ the loader's city list (M5)
-- Reference data for the city suggestion; no contract data. Read with the loader's ingest
-- permission only.
GRANT SELECT (id, name_ar, is_system) ON app.cities TO lease_ingest_rw;
CREATE POLICY cities_loader_select ON app.cities
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest'));
GRANT SELECT (city_id, variant) ON app.city_variants TO lease_ingest_rw;
CREATE POLICY city_variants_loader_select ON app.city_variants
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest'));

-- ================================================================ ingest.enqueue_document
GRANT CREATE ON SCHEMA ingest TO lease_ingest_definer;
SET LOCAL ROLE lease_ingest_definer;

CREATE FUNCTION ingest._fetch_audit(p_outcome text, p_document uuid, p_detail jsonb) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    INSERT INTO app.audit_log (actor_user_id, action, outcome, target_type, target_id, detail)
    VALUES (NULL, 'sync.document', p_outcome, 'contract_document', p_document::text, p_detail)
$$;

-- Registers one synced file. Codes: 'new_contract', 'new_version', 'duplicate',
-- 'rejected:invalid_argument'. The source's own values are stored as provenance; nothing in them
-- is interpreted. A new contract starts in the reserved UNASSIGNED city with the provisional
-- number DOC-<first 16 hex digits of the content hash> (phase4-plan.md section 1).
CREATE FUNCTION ingest.enqueue_document(
    p_source_item_id text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_contract uuid;
    v_city uuid;
    v_archived boolean;
    v_version integer;
    v_document uuid;
    v_job uuid;
    v_code text;
BEGIN
    IF p_source_item_id IS NULL OR char_length(p_source_item_id) NOT BETWEEN 1 AND 256
       OR p_source_etag IS NULL OR char_length(p_source_etag) NOT BETWEEN 1 AND 256
       OR p_source_path IS NULL OR char_length(p_source_path) NOT BETWEEN 1 AND 1024
       OR p_source_modified_at IS NULL
       OR p_source_modified_by IS NULL OR char_length(p_source_modified_by) NOT BETWEEN 1 AND 320
       OR p_content_sha256 IS NULL OR octet_length(p_content_sha256) <> 32 THEN
        PERFORM ingest._fetch_audit('rejected', NULL, jsonb_build_object('code', 'invalid_argument'));
        RETURN 'rejected:invalid_argument';
    END IF;
    -- One registration at a time: the duplicate and version checks below must not race.
    PERFORM pg_advisory_xact_lock(7203114003);

    SELECT d.id INTO v_document FROM app.contract_documents d WHERE d.content_sha256 = p_content_sha256;
    IF v_document IS NOT NULL THEN
        PERFORM ingest._fetch_audit('ok', v_document, jsonb_build_object('code', 'duplicate'));
        RETURN 'duplicate';
    END IF;

    SELECT d.contract_id, d.version INTO v_contract, v_version
    FROM app.contract_documents d
    WHERE d.source_item_id = p_source_item_id
    ORDER BY d.version DESC
    LIMIT 1;
    IF v_contract IS NULL THEN
        INSERT INTO app.contracts (contract_number)
        VALUES ('DOC-' || upper(substr(encode(p_content_sha256, 'hex'), 1, 16)))
        RETURNING id INTO v_contract;
        v_version := 1;
        v_code := 'new_contract';
    ELSE
        v_version := v_version + 1;
        v_code := 'new_version';
    END IF;

    -- The document and the job carry the contract's city and archive flag (composite foreign
    -- keys). An administrator may assign the city or archive the contract at this very moment;
    -- this function cannot lock the contract row (it holds no UPDATE there, on purpose), so a
    -- refused insert is tried again with the values as they are now.
    FOR v_attempt IN 1..3 LOOP
        SELECT c.city_id, c.archived INTO v_city, v_archived FROM app.contracts c WHERE c.id = v_contract;
        BEGIN
            INSERT INTO app.contract_documents (contract_id, city_id, archived, version,
                source_item_id, source_etag, source_path, source_modified_at, source_modified_by,
                content_sha256)
            VALUES (v_contract, v_city, v_archived, v_version, p_source_item_id, p_source_etag,
                p_source_path, p_source_modified_at, p_source_modified_by, p_content_sha256)
            RETURNING id INTO v_document;

            INSERT INTO app.ingestion_jobs (contract_id, city_id, archived, document_id,
                content_sha256, kind, submitted_by)
            VALUES (v_contract, v_city, v_archived, v_document, p_content_sha256, 'sync',
                    '00000000-0000-0000-0002-000000000001')
            RETURNING id INTO v_job;
            EXIT;
        EXCEPTION WHEN foreign_key_violation THEN
            IF v_attempt = 3 THEN
                RAISE;
            END IF;
        END;
    END LOOP;

    PERFORM ingest._fetch_audit('ok', v_document,
        jsonb_build_object('code', v_code, 'version', v_version, 'job', v_job));
    RETURN v_code;
END
$$;

REVOKE ALL ON FUNCTION ingest._fetch_audit(text, uuid, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION ingest.enqueue_document(text, text, text, timestamptz, text, bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ingest.enqueue_document(text, text, text, timestamptz, text, bytea) TO lease_fetch_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA ingest FROM lease_ingest_definer;
