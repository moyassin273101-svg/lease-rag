-- 0037 — P-23, part 2: uploads (docs/design/p23-uploads-design.md, approved to build by the
-- Architect on 2026-12-28; contract: docs/design/frontend-api-needs.md, "Contracts access and
-- upload").
--
-- DESTRUCTIVE BY NAME, FOR THE LEAD'S APPROVAL. Three objects are dropped and replaced; no row
-- is deleted and no column is dropped:
--   1. the constraint  contract_documents_content_sha256_key  UNIQUE (content_sha256)
--      -> the unique index contract_documents_live_sha256_key, over documents that an
--         administrator did not reject. A rejected document no longer blocks its bytes.
--   2. the index  ingestion_jobs_open_sha256_key  (one open job a content)
--      -> ingestion_jobs_open_document_key (one open job a document).
--   3. the check  ingestion_jobs_kind_check  -> the same check with the kind 'upload'.
--
-- What it adds:
--   * app.uploads: who uploaded what, for which city or target, and what became of it. RLS
--     ENABLE and FORCE; the runtime role reads its own rows and writes nothing.
--   * contract_documents.awaiting_decision / rejected_at / rejected_by, with check constraints:
--     a version that waits for the administrator, or that was rejected, is never current.
--   * the login group lease_mover_x (the mover of uploaded files): EXECUTE on three functions
--     of the schema ingest, no table grant.
--   * functions. Called by the API as the user (schema authz, owner lease_authz_definer):
--     upload_admission, submit_upload, list_uploads, get_upload, list_upload_decisions,
--     get_upload_decision, accept_upload, reject_upload, renewed_contracts. Called by the mover
--     (schema ingest, owner lease_ingest_definer): received_uploads, store_upload,
--     reject_upload.
--   * restated, same arguments: ingest._enqueue, authz.request_reprocess,
--     authz.request_page_image_backfill (they follow the rule "rejected documents do not
--     count").
--
-- Reading guide:
--   VIA_APP    pg_has_role(session_user, 'lease_app_rw', 'MEMBER'): inside a function called by
--              the runtime role.
--   VIA_MOVER  pg_has_role(session_user, 'lease_mover_x', 'MEMBER'): inside a function called
--              by the mover login.
--
-- Precondition: the role lease_mover_x exists. A new database gets it from the bootstrap script
-- (docker/postgres/initdb/10-bootstrap.sh); an existing development database gets it from
-- scripts/dev/add-mover-role.sh, run once before this migration.

-- ================================================================ documents
ALTER TABLE app.contract_documents
    -- A version an upload brought to an existing contract; cleared only by authz.accept_upload.
    ADD COLUMN awaiting_decision boolean NOT NULL DEFAULT false,
    -- Set by authz.reject_upload (with the actor), or by ingest.store_upload without an actor
    -- when the same bytes are uploaded again after a processing that failed for the file
    -- itself. Never cleared.
    ADD COLUMN rejected_at timestamptz,
    ADD COLUMN rejected_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
    ADD CONSTRAINT contract_documents_rejected_by_with_time
        CHECK (rejected_by IS NULL OR rejected_at IS NOT NULL),
    -- Whoever writes: neither a waiting nor a rejected version is the current one.
    ADD CONSTRAINT contract_documents_waiting_not_current
        CHECK (NOT (is_current AND awaiting_decision)),
    ADD CONSTRAINT contract_documents_rejected_not_current
        CHECK (NOT (is_current AND rejected_at IS NOT NULL)),
    ADD CONSTRAINT contract_documents_rejected_not_waiting
        CHECK (NOT (awaiting_decision AND rejected_at IS NOT NULL));
-- Foreign key.
CREATE INDEX contract_documents_rejected_by_idx
    ON app.contract_documents (rejected_by) WHERE rejected_by IS NOT NULL;

-- Drop 1 of 3. A known content is stored once among the documents that were not rejected.
ALTER TABLE app.contract_documents DROP CONSTRAINT contract_documents_content_sha256_key;
CREATE UNIQUE INDEX contract_documents_live_sha256_key
    ON app.contract_documents (content_sha256) WHERE rejected_at IS NULL;

-- ================================================================ jobs
-- Drop 2 of 3. One open job a document. With one live document a content, and no new job for a
-- rejected document, this is the rule of 0011; a job still open on a document when it is
-- rejected cannot block the job of the same bytes uploaded again.
DROP INDEX app.ingestion_jobs_open_sha256_key;
CREATE UNIQUE INDEX ingestion_jobs_open_document_key ON app.ingestion_jobs (document_id)
    WHERE status IN ('queued', 'running');

-- Drop 3 of 3. The job of an uploaded file.
ALTER TABLE app.ingestion_jobs DROP CONSTRAINT ingestion_jobs_kind_check;
ALTER TABLE app.ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_kind_check CHECK (kind IN ('sync', 'reprocess', 'upload'));

-- ================================================================ app.uploads
-- Not a queue: nothing polls it for work except the mover's list of files it has to scan.
-- No file name, no path: the ID names the file in the quarantine, the hash names it in the
-- store.
CREATE TABLE app.uploads (
    -- Made by the API before the body is read; the name of the file in the quarantine.
    id                 uuid        PRIMARY KEY,
    uploaded_by        uuid        NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
    kind               text        NOT NULL CHECK (kind IN ('new', 'version', 'renewal')),
    -- 'new': the city the uploader named, a suggestion. Otherwise the target's city at upload.
    city_id            uuid        NOT NULL REFERENCES app.cities (id) ON DELETE RESTRICT,
    target_contract_id uuid        REFERENCES app.contracts (id) ON DELETE RESTRICT,
    content_sha256     bytea       NOT NULL CHECK (octet_length(content_sha256) = 32),
    byte_size          bigint      NOT NULL CHECK (byte_size BETWEEN 1 AND 20971520),
    -- From the file name, after the normalization of P-22; the rule of contract_documents.
    showroom_suggested text,
    status             text        NOT NULL DEFAULT 'received'
                                   CHECK (status IN ('received', 'stored', 'rejected')),
    -- The closed list of the contract. Set here only for a rejection recorded on this row (the
    -- mover's, the administrator's); the reason of a failed job is derived when it is read.
    reason_code        text        CHECK (reason_code IN (
                                       'not_a_pdf', 'encrypted', 'too_many_pages', 'too_large',
                                       'damaged', 'malware', 'no_readable_text', 'duplicate',
                                       'rejected_by_admin', 'try_again_later', 'upload_again',
                                       'page_image_too_large')),
    rejected_at        timestamptz,
    -- The contract that holds the uploaded document, the document and its job, once stored.
    contract_id        uuid,
    document_id        uuid,
    job_id             uuid        REFERENCES app.ingestion_jobs (id) ON DELETE RESTRICT,
    stored_at          timestamptz,
    -- The administrator's decision (section 6 of the design).
    decision           text        CHECK (decision IN ('accepted', 'rejected')),
    decision_reason    text        CHECK (decision_reason IN (
                                       'wrong_document', 'wrong_target', 'wrong_kind',
                                       'unreadable', 'superseded', 'other')),
    decided_by         uuid        REFERENCES app.users (id) ON DELETE RESTRICT,
    decided_at         timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uploads_target_for_kind CHECK ((kind = 'new') = (target_contract_id IS NULL)),
    CONSTRAINT uploads_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT,
    CONSTRAINT uploads_rejection_complete
        CHECK ((status = 'rejected') = (reason_code IS NOT NULL)
               AND (status = 'rejected') = (rejected_at IS NOT NULL)),
    CONSTRAINT uploads_stored_complete
        CHECK ((stored_at IS NULL) = (document_id IS NULL)
               AND (stored_at IS NULL) = (contract_id IS NULL)
               AND (stored_at IS NULL) = (job_id IS NULL)
               AND (status <> 'stored' OR stored_at IS NOT NULL)),
    CONSTRAINT uploads_decision_complete
        CHECK ((decision IS NULL) = (decided_by IS NULL)
               AND (decision IS NULL) = (decided_at IS NULL)
               AND (decision_reason IS NOT NULL) = (decision IS NOT DISTINCT FROM 'rejected')
               AND (decision IS NULL OR stored_at IS NOT NULL)),
    CONSTRAINT uploads_showroom_suggested_check CHECK (
        showroom_suggested IS NULL
        OR (char_length(showroom_suggested) BETWEEN 1 AND 120
            AND showroom_suggested = btrim(showroom_suggested)
            AND showroom_suggested !~ '  '
            AND showroom_suggested IS NFC NORMALIZED))
);
-- The RLS predicate column, and the uploader's list (newest first) and daily count.
CREATE INDEX uploads_uploaded_by_created_idx ON app.uploads (uploaded_by, created_at DESC, id DESC);
-- The duplicate rule.
CREATE INDEX uploads_content_sha256_idx ON app.uploads (content_sha256);
-- The mover's list, the quarantine cap and the age of the oldest waiting file.
CREATE INDEX uploads_received_idx ON app.uploads (created_at) WHERE status = 'received';
-- The administrator's queue, oldest first.
CREATE INDEX uploads_undecided_idx ON app.uploads (created_at, id)
    WHERE status = 'stored' AND decision IS NULL;
-- Foreign keys.
CREATE INDEX uploads_city_id_idx ON app.uploads (city_id);
CREATE INDEX uploads_target_contract_id_idx ON app.uploads (target_contract_id)
    WHERE target_contract_id IS NOT NULL;
CREATE INDEX uploads_document_fkey_idx ON app.uploads (document_id, contract_id)
    WHERE document_id IS NOT NULL;
CREATE INDEX uploads_job_id_idx ON app.uploads (job_id) WHERE job_id IS NOT NULL;
CREATE INDEX uploads_decided_by_idx ON app.uploads (decided_by) WHERE decided_by IS NOT NULL;

ALTER TABLE app.uploads ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.uploads FORCE ROW LEVEL SECURITY;

-- The runtime role has no privilege on this table and no policy: a user's own uploads, with
-- the administrator's reason, are reachable through authz.list_uploads and authz.get_upload
-- only, and administrators read uploads through the decision functions below.

GRANT SELECT, INSERT (id, uploaded_by, kind, city_id, target_contract_id, content_sha256,
                      byte_size, showroom_suggested),
      UPDATE (status, reason_code, rejected_at, decision, decision_reason, decided_by, decided_at)
    ON app.uploads TO lease_authz_definer;
CREATE POLICY uploads_authz_select ON app.uploads
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY uploads_authz_insert ON app.uploads
    FOR INSERT TO lease_authz_definer
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));
CREATE POLICY uploads_authz_update ON app.uploads
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

GRANT SELECT,
      UPDATE (status, reason_code, rejected_at, contract_id, document_id, job_id, stored_at)
    ON app.uploads TO lease_ingest_definer;
CREATE POLICY uploads_moverfn_select ON app.uploads
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY uploads_moverfn_update ON app.uploads
    FOR UPDATE TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));

-- ================================================================ definer privileges
-- authz: the administrator's decision writes the three marks of a document version.
GRANT UPDATE (awaiting_decision, is_current, rejected_at, rejected_by)
    ON app.contract_documents TO lease_authz_definer;
CREATE POLICY contract_documents_authz_update ON app.contract_documents
    FOR UPDATE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ingest: the mover's path creates the contract (new, renewal), the document and the job, as
-- the fetch path does (0019), and reads what the duplicate rule needs.
GRANT USAGE ON SCHEMA ingest TO lease_mover_x;
GRANT SELECT (rejected_at, awaiting_decision, current_run_id, attention, is_current),
      INSERT (awaiting_decision), UPDATE (rejected_at, awaiting_decision)
    ON app.contract_documents TO lease_ingest_definer;
CREATE POLICY contracts_moverfn_select ON app.contracts
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY contracts_moverfn_insert ON app.contracts
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY contract_documents_moverfn_select ON app.contract_documents
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY contract_documents_moverfn_insert ON app.contract_documents
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY contract_documents_moverfn_update ON app.contract_documents
    FOR UPDATE TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY ingestion_jobs_moverfn_select ON app.ingestion_jobs
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY ingestion_jobs_moverfn_insert ON app.ingestion_jobs
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_mover_x', 'MEMBER'));
CREATE POLICY audit_log_moverfn_insert ON app.audit_log
    FOR INSERT TO lease_ingest_definer
    WITH CHECK (pg_has_role(session_user, 'lease_mover_x', 'MEMBER') AND actor_user_id IS NULL);

-- ================================================================ the reason code of a failure
-- The one place where an internal error class of a job becomes a code of the closed list the
-- uploader sees. Everything that is not the file's fault is 'try_again_later'. Reads no table.
CREATE FUNCTION app.upload_reason(p_error_class text) RETURNS text
    LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp
AS $$
    SELECT CASE
        WHEN p_error_class = 'a0_encrypted' THEN 'encrypted'
        WHEN p_error_class IN ('a0_page_limit', 'a1_page_limit') THEN 'too_many_pages'
        WHEN p_error_class IN ('a0_file_too_large', 'input_too_large') THEN 'too_large'
        WHEN p_error_class = 'a1_page_image_too_large' THEN 'page_image_too_large'
        WHEN p_error_class IN ('a2_ocr_failed', 'a2_ocr_text_too_long', 'no_searchable_text')
            THEN 'no_readable_text'
        WHEN p_error_class IN ('a0_unreadable', 'a1_unreadable', 'a0_javascript',
                               'a0_embedded_files', 'a0_failed', 'a1_failed', 'a2_failed',
                               'invalid_stage_a_output') THEN 'damaged'
        ELSE 'try_again_later'
    END
$$;
REVOKE ALL ON FUNCTION app.upload_reason(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.upload_reason(text) TO lease_authz_definer, lease_ingest_definer;

-- ================================================================ authz functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- The state the uploader sees, its reason code and since when, derived from the upload row,
-- the latest job of its document, the document and its contract. Nothing is stored twice.
CREATE FUNCTION authz._upload_state(p_upload_id uuid)
    RETURNS TABLE (state text, reason_code text, since timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT
        CASE
            WHEN u.status = 'rejected' THEN 'rejected'
            WHEN u.status = 'received' THEN 'queued'
            WHEN u.decision = 'accepted' THEN 'confirmed'
            WHEN u.kind <> 'version' AND c.number_confirmed_at IS NOT NULL THEN 'confirmed'
            WHEN j.status = 'queued' AND j.attempts = 0 THEN 'queued'
            WHEN j.status IN ('queued', 'running') THEN 'processing'
            WHEN j.status IN ('failed', 'dead', 'integrity_mismatch') THEN 'rejected'
            WHEN d.current_run_id IS NULL THEN 'rejected'
            ELSE 'awaiting_confirmation'
        END,
        CASE
            WHEN u.status = 'rejected' THEN u.reason_code
            WHEN u.status = 'received' OR u.decision = 'accepted'
                 OR (u.kind <> 'version' AND c.number_confirmed_at IS NOT NULL)
                 OR j.status IN ('queued', 'running') THEN NULL
            WHEN j.status IN ('failed', 'dead', 'integrity_mismatch')
                THEN app.upload_reason(j.last_error_class)
            WHEN d.current_run_id IS NULL
                THEN app.upload_reason(coalesce(d.attention, 'no_searchable_text'))
        END,
        CASE
            WHEN u.status = 'rejected' THEN u.rejected_at
            WHEN u.status = 'received' THEN u.created_at
            ELSE coalesce(j.updated_at, u.stored_at)
        END
    FROM app.uploads u
    LEFT JOIN app.contract_documents d ON d.id = u.document_id
    LEFT JOIN app.contracts c ON c.id = u.contract_id
    LEFT JOIN LATERAL (
        SELECT x.status, x.attempts, x.last_error_class, x.updated_at
        FROM app.ingestion_jobs x
        WHERE x.document_id = u.document_id
        ORDER BY x.created_at DESC, x.id DESC
        LIMIT 1
    ) j ON true
    WHERE u.id = p_upload_id
$$;

-- The limits that need no file: NULL, or the internal name of the limit that is reached. The
-- answer to the user never says which one it was; the audit row does.
--   daily        30 uploads in 24 hours (one rejected with 'upload_again' does not count)
--   quarantine   2 GiB of files that are not scanned yet, this one included
--   unfinished   30 uploads received or with an open job
--   scan_backlog the oldest file has waited for its scan for more than 30 minutes
CREATE FUNCTION authz._upload_limit(p_actor uuid, p_size bigint) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT CASE
        WHEN (SELECT count(*) FROM app.uploads u
              WHERE u.uploaded_by = p_actor AND u.created_at > now() - interval '24 hours'
                AND u.reason_code IS DISTINCT FROM 'upload_again') >= 30 THEN 'daily'
        WHEN (SELECT coalesce(sum(u.byte_size), 0) FROM app.uploads u
              WHERE u.status = 'received') + greatest(coalesce(p_size, 0), 0) > 2147483648
            THEN 'quarantine'
        WHEN (SELECT count(*) FROM app.uploads u
              WHERE u.status = 'received'
                 OR (u.status = 'stored'
                     AND EXISTS (SELECT 1 FROM app.ingestion_jobs j
                                 WHERE j.document_id = u.document_id
                                   AND j.status IN ('queued', 'running')))) >= 30
            THEN 'unfinished'
        WHEN EXISTS (SELECT 1 FROM app.uploads u
                     WHERE u.status = 'received' AND u.created_at < now() - interval '30 minutes')
            THEN 'scan_backlog'
    END
$$;

-- Transaction A of the upload request: everything that can be refused before a byte of the
-- file is read. 'ok', 'denied:…', or 'rejected:upload_limit'. p_local is a refusal the API
-- process decided itself ('disk_space', 'in_flight') and passes here only to have it audited.
CREATE FUNCTION authz.upload_admission(p_declared_size bigint, p_local text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'upload.submit';
    v_actor uuid;
    v_limit text;
    v_denied text := authz._authorize(c_action, 'contract:upload', 'upload', NULL);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_local IS NOT NULL AND p_local NOT IN ('disk_space', 'in_flight') THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'upload', NULL);
    END IF;
    v_limit := coalesce(p_local, authz._upload_limit(v_actor, p_declared_size));
    IF v_limit IS NOT NULL THEN
        PERFORM authz._audit(v_actor, c_action, 'rejected', 'upload_limit', 'upload', NULL,
                             jsonb_build_object('limit', v_limit));
        RETURN 'rejected:upload_limit';
    END IF;
    RETURN 'ok';
END
$$;

-- Transaction B: the file is in the quarantine; everything is checked again, from the database
-- only. Returns 'ok', 'existing:<upload id>' (the caller's own earlier upload of the same
-- file, kind and target that still counts), 'denied:…', or 'rejected:<reason>':
--   invalid_argument   a value of the wrong form (the API answers 422)
--   not_found          the city or the target is not one the caller may upload to: unknown,
--                      unreadable, outside the caller's cities, reserved, inactive,
--                      unconfirmed or archived, all alike (404)
--   upload_limit       a limit (429)
-- OPEN-31: a caller who also holds contract:assign_city uploads into any active city that is
-- not the reserved one, and targets any contract they can read; every other caller stays in
-- their own cities. contract:read_all alone widens nothing.
CREATE FUNCTION authz.submit_upload(
    p_upload_id uuid, p_kind text, p_city_id uuid, p_contract_id uuid,
    p_content_sha256 bytea, p_byte_size bigint, p_showroom text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'upload.submit';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_wide boolean;
    v_city uuid;
    v_row record;
    v_existing uuid;
    v_limit text;
    v_showroom text := CASE WHEN authz._showroom_ok(p_showroom) THEN p_showroom END;
    v_denied text := authz._authorize(c_action, 'contract:upload', 'upload', p_upload_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_upload_id IS NULL OR p_kind IS NULL OR p_kind NOT IN ('new', 'version', 'renewal')
       OR p_content_sha256 IS NULL OR octet_length(p_content_sha256) <> 32
       OR p_byte_size IS NULL OR p_byte_size NOT BETWEEN 1 AND 20971520
       OR (p_kind = 'new') <> (p_contract_id IS NULL)
       OR (p_kind = 'new') <> (p_city_id IS NOT NULL) THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'upload', NULL);
    END IF;
    v_wide := authz._holds(v_actor, 'contract:assign_city');
    IF p_kind = 'new' THEN
        -- Locked until the end of the transaction: the city cannot be switched off between
        -- this check and the write (F-104).
        PERFORM 1 FROM app.cities c WHERE c.id = p_city_id FOR SHARE;
        IF NOT EXISTS (SELECT 1 FROM app.cities c
                       WHERE c.id = p_city_id AND NOT c.is_system AND c.is_active)
           OR NOT (v_wide OR EXISTS (SELECT 1 FROM app.user_cities uc
                                     WHERE uc.user_id = v_actor AND uc.city_id = p_city_id)) THEN
            RETURN authz._reject(c_action, 'not_found', 'upload', NULL);
        END IF;
        v_city := p_city_id;
    ELSE
        SELECT c.city_id, c.archived, c.number_confirmed_at INTO v_row
        FROM app.contracts c WHERE c.id = p_contract_id FOR SHARE;
        IF NOT FOUND OR v_row.archived OR v_row.number_confirmed_at IS NULL
           OR v_row.city_id = c_unassigned
           OR NOT authz._can_read_contract(v_actor, p_contract_id)
           OR NOT (v_wide OR EXISTS (SELECT 1 FROM app.user_cities uc
                                     WHERE uc.user_id = v_actor
                                       AND uc.city_id = v_row.city_id)) THEN
            RETURN authz._reject(c_action, 'not_found', 'upload', NULL);
        END IF;
        v_city := v_row.city_id;
    END IF;
    -- Two requests of one user with the same file at the same moment: one of them is the
    -- earlier upload of the other.
    PERFORM pg_catalog.pg_advisory_xact_lock(
        5037, pg_catalog.hashtext(v_actor::text || pg_catalog.encode(p_content_sha256, 'hex')));
    -- The caller's own earlier upload that still counts (design 2.4), newest first.
    SELECT u.id INTO v_existing
    FROM app.uploads u, LATERAL authz._upload_state(u.id) s
    WHERE u.uploaded_by = v_actor AND u.content_sha256 = p_content_sha256
      AND u.kind = p_kind AND u.target_contract_id IS NOT DISTINCT FROM p_contract_id
      AND (s.state <> 'rejected'
           OR s.reason_code = 'try_again_later'
           OR (s.reason_code IN ('not_a_pdf', 'encrypted', 'too_many_pages', 'too_large',
                                 'damaged', 'malware', 'no_readable_text',
                                 'page_image_too_large')
               AND s.since > now() - interval '7 days'))
    ORDER BY u.created_at DESC, u.id DESC
    LIMIT 1;
    IF v_existing IS NOT NULL THEN
        PERFORM authz._audit(v_actor, c_action, 'ok', 'existing', 'upload', v_existing::text, NULL);
        RETURN 'existing:' || v_existing::text;
    END IF;
    -- The limits are read before the insert: every submission takes this one lock first, so
    -- two at the same moment cannot both pass a limit that only one of them fits under.
    PERFORM pg_catalog.pg_advisory_xact_lock(5037, pg_catalog.hashtext('upload.limits'));
    v_limit := authz._upload_limit(v_actor, p_byte_size);
    IF v_limit IS NOT NULL THEN
        PERFORM authz._audit(v_actor, c_action, 'rejected', 'upload_limit', 'upload', NULL,
                             jsonb_build_object('limit', v_limit));
        RETURN 'rejected:upload_limit';
    END IF;
    BEGIN
        INSERT INTO app.uploads (id, uploaded_by, kind, city_id, target_contract_id,
                                 content_sha256, byte_size, showroom_suggested)
        VALUES (p_upload_id, v_actor, p_kind, v_city, p_contract_id, p_content_sha256,
                p_byte_size, v_showroom);
    EXCEPTION WHEN unique_violation THEN
        -- The ID is made by the server for each request; a second use is refused.
        RETURN authz._reject(c_action, 'invalid_argument', 'upload', NULL);
    END;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'upload', p_upload_id::text,
        jsonb_build_object('kind', p_kind, 'city_id', v_city, 'target_contract_id', p_contract_id,
                           'size', p_byte_size));
    RETURN 'ok';
END
$$;

-- The uploader's items: own uploads only, and only for a holder of contract:upload. One row
-- for p_only, or a page newest first, before the cursor (p_before, p_before_id).
-- target_contract_number: only while the caller can read the target. contract_id: only after
-- the confirmation or acceptance, and only while the caller can read the contract.
CREATE FUNCTION authz._own_uploads(p_only uuid, p_limit integer, p_before timestamptz,
                                   p_before_id uuid)
    RETURNS TABLE (
        id uuid, kind text, state text, reason_code text, showroom_suggested text,
        created_at timestamptz, city_id uuid, city_code text, city_name text, city_name_ar text,
        target_contract_number text, contract_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id, u.kind, s.state, s.reason_code, u.showroom_suggested, u.created_at,
           ci.id, ci.code, ci.name, ci.name_ar,
           (SELECT t.contract_number FROM app.contracts t
            WHERE t.id = u.target_contract_id
              AND authz._can_read_contract(authz._actor(), t.id)),
           CASE WHEN s.state = 'confirmed'
                     AND authz._can_read_contract(authz._actor(), u.contract_id)
                THEN u.contract_id END
    FROM app.uploads u
    JOIN app.cities ci ON ci.id = u.city_id
    CROSS JOIN LATERAL authz._upload_state(u.id) s
    WHERE u.uploaded_by = authz._actor()
      AND authz._holds(authz._actor(), 'contract:upload')
      AND (p_only IS NULL OR u.id = p_only)
      AND (p_before IS NULL OR (u.created_at, u.id) < (p_before, p_before_id))
    ORDER BY u.created_at DESC, u.id DESC
    LIMIT p_limit
$$;

CREATE FUNCTION authz.list_uploads(p_limit integer, p_before timestamptz, p_before_id uuid)
    RETURNS TABLE (
        id uuid, kind text, state text, reason_code text, showroom_suggested text,
        created_at timestamptz, city_id uuid, city_code text, city_name text, city_name_ar text,
        target_contract_number text, contract_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT * FROM authz._own_uploads(NULL, least(greatest(coalesce(p_limit, 20), 1), 101),
                                     p_before, p_before_id)
$$;

-- No row for an upload of someone else or an unknown ID: the API answers 404 for both.
CREATE FUNCTION authz.get_upload(p_upload_id uuid)
    RETURNS TABLE (
        id uuid, kind text, state text, reason_code text, showroom_suggested text,
        created_at timestamptz, city_id uuid, city_code text, city_name text, city_name_ar text,
        target_contract_number text, contract_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT * FROM authz._own_uploads(p_upload_id, 1, NULL, NULL) WHERE p_upload_id IS NOT NULL
$$;

-- The administrator's items (contract:assign_city). Only uploads whose target, if any, the
-- caller can read. document_id is for the API (it reads the pictures and readings of that
-- document as the caller, under RLS) and is never sent to the browser.
CREATE FUNCTION authz._upload_decisions(p_only uuid)
    RETURNS TABLE (
        id uuid, kind text, state text, reason_code text, showroom_suggested text,
        created_at timestamptz, uploader_id uuid, uploader_name text,
        city_id uuid, city_code text, city_name text, city_name_ar text,
        target_id uuid, target_number text,
        contract_id uuid, document_id uuid, document_version integer, page_count integer,
        has_page_images boolean, current_version integer,
        decision_reason text, decided_by uuid, decided_by_name text, decided_at timestamptz,
        undecided boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id, u.kind, s.state, s.reason_code, u.showroom_suggested, u.created_at,
           up.id, up.display_name,
           ci.id, ci.code, ci.name, ci.name_ar,
           t.id, t.contract_number,
           u.contract_id, u.document_id, d.version, d.page_count,
           (d.page_count > 0
            AND d.page_count = (SELECT count(*) FROM app.page_images i
                                WHERE i.document_id = d.id AND i.contract_id = d.contract_id)),
           CASE WHEN u.kind = 'version'
                THEN coalesce((SELECT o.version FROM app.contract_documents o
                               WHERE o.contract_id = u.target_contract_id AND o.is_current), 0)
           END,
           u.decision_reason, u.decided_by, dec.display_name, u.decided_at,
           (u.status = 'stored' AND u.decision IS NULL)
    FROM app.uploads u
    JOIN app.users up ON up.id = u.uploaded_by
    LEFT JOIN app.contracts t ON t.id = u.target_contract_id
    -- The suggested city of a new contract; the target's city as it is now otherwise.
    JOIN app.cities ci ON ci.id = coalesce(t.city_id, u.city_id)
    LEFT JOIN app.contract_documents d ON d.id = u.document_id
    LEFT JOIN app.users dec ON dec.id = u.decided_by
    CROSS JOIN LATERAL authz._upload_state(u.id) s
    WHERE authz._holds(authz._actor(), 'contract:assign_city')
      AND (p_only IS NULL OR u.id = p_only)
      AND (u.target_contract_id IS NULL
           OR authz._can_read_contract(authz._actor(), u.target_contract_id))
$$;

-- p_state 'awaiting_confirmation': oldest first, after the cursor. 'all': newest first, before
-- the cursor. Any other value gives no row.
CREATE FUNCTION authz.list_upload_decisions(
    p_state text, p_limit integer, p_cursor_at timestamptz, p_cursor_id uuid
)
    RETURNS TABLE (
        id uuid, kind text, state text, reason_code text, showroom_suggested text,
        created_at timestamptz, uploader_id uuid, uploader_name text,
        city_id uuid, city_code text, city_name text, city_name_ar text,
        target_id uuid, target_number text,
        contract_id uuid, document_id uuid, document_version integer, page_count integer,
        has_page_images boolean, current_version integer,
        decision_reason text, decided_by uuid, decided_by_name text, decided_at timestamptz,
        undecided boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    (SELECT x.* FROM authz._upload_decisions(NULL) x
     WHERE p_state = 'awaiting_confirmation' AND x.undecided
       AND x.state = 'awaiting_confirmation'
       AND (p_cursor_at IS NULL OR (x.created_at, x.id) > (p_cursor_at, p_cursor_id))
     ORDER BY x.created_at, x.id
     LIMIT least(greatest(coalesce(p_limit, 20), 1), 101))
    UNION ALL
    (SELECT x.* FROM authz._upload_decisions(NULL) x
     WHERE p_state = 'all'
       AND (p_cursor_at IS NULL OR (x.created_at, x.id) < (p_cursor_at, p_cursor_id))
     ORDER BY x.created_at DESC, x.id DESC
     LIMIT least(greatest(coalesce(p_limit, 20), 1), 101))
$$;

CREATE FUNCTION authz.get_upload_decision(p_upload_id uuid)
    RETURNS TABLE (
        id uuid, kind text, state text, reason_code text, showroom_suggested text,
        created_at timestamptz, uploader_id uuid, uploader_name text,
        city_id uuid, city_code text, city_name text, city_name_ar text,
        target_id uuid, target_number text,
        contract_id uuid, document_id uuid, document_version integer, page_count integer,
        has_page_images boolean, current_version integer,
        decision_reason text, decided_by uuid, decided_by_name text, decided_at timestamptz,
        undecided boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT * FROM authz._upload_decisions(p_upload_id) WHERE p_upload_id IS NOT NULL
$$;

-- Accepts an uploaded version: it becomes the current version of its contract. Codes: 'ok',
-- 'denied:…', 'rejected:not_found' (unknown, a target the caller cannot read, not a version),
-- 'rejected:invalid_argument', 'rejected:not_waiting', 'rejected:stale' (p_current_version is
-- not the current version any more), 'rejected:not_newer' (the version is not higher than the
-- current one), 'rejected:no_page_images'. Under the promotion lock of the loader (class 5022,
-- the contract), so a load and an acceptance never interleave.
CREATE FUNCTION authz.accept_upload(p_upload_id uuid, p_current_version integer) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'upload.accept';
    v_actor uuid;
    v_upload record;
    v_doc record;
    v_current integer;
    v_denied text := authz._authorize(c_action, 'contract:assign_city', 'upload', p_upload_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_upload_id IS NULL OR p_current_version IS NULL OR p_current_version < 0 THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'upload', NULL);
    END IF;
    SELECT u.kind, u.uploaded_by, u.target_contract_id, u.contract_id, u.document_id
    INTO v_upload FROM app.uploads u WHERE u.id = p_upload_id;
    -- Unknown, of another kind, and a target the caller cannot read: one answer.
    IF NOT FOUND OR v_upload.kind <> 'version'
       OR NOT authz._can_read_contract(v_actor, v_upload.target_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'upload', p_upload_id::text);
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(
        5022, pg_catalog.hashtext(v_upload.target_contract_id::text));
    PERFORM 1 FROM app.uploads u WHERE u.id = p_upload_id FOR UPDATE;
    -- The row lock authz.move_contract and the confirmation take: neither runs from here on.
    PERFORM 1 FROM app.contracts c WHERE c.id = v_upload.target_contract_id FOR UPDATE;
    -- Again under the locks: a move could have taken the target out of the caller's reach.
    IF NOT authz._can_read_contract(v_actor, v_upload.target_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'upload', p_upload_id::text);
    END IF;
    IF (SELECT s.state FROM authz._upload_state(p_upload_id) s)
           IS DISTINCT FROM 'awaiting_confirmation'
       OR EXISTS (SELECT 1 FROM app.contracts c
                  WHERE c.id = v_upload.target_contract_id AND c.archived) THEN
        RETURN authz._reject(c_action, 'not_waiting', 'upload', p_upload_id::text);
    END IF;
    SELECT d.version, d.page_count, d.awaiting_decision INTO v_doc
    FROM app.contract_documents d WHERE d.id = v_upload.document_id FOR UPDATE;
    IF NOT v_doc.awaiting_decision THEN
        RETURN authz._reject(c_action, 'not_waiting', 'upload', p_upload_id::text);
    END IF;
    SELECT coalesce(max(o.version), 0) INTO v_current
    FROM app.contract_documents o
    WHERE o.contract_id = v_upload.target_contract_id AND o.is_current;
    IF v_doc.version <= v_current THEN
        RETURN authz._reject(c_action, 'not_newer', 'upload', p_upload_id::text);
    END IF;
    IF p_current_version <> v_current THEN
        RETURN authz._reject(c_action, 'stale', 'upload', p_upload_id::text);
    END IF;
    -- Nothing is accepted that could not be seen (the rule of 0035).
    IF coalesce(v_doc.page_count, 0) = 0
       OR v_doc.page_count <> (SELECT count(*) FROM app.page_images i
                               WHERE i.document_id = v_upload.document_id
                                 AND i.contract_id = v_upload.contract_id) THEN
        RETURN authz._reject(c_action, 'no_page_images', 'upload', p_upload_id::text);
    END IF;
    UPDATE app.contract_documents o SET is_current = false
    WHERE o.contract_id = v_upload.target_contract_id AND o.is_current;
    UPDATE app.contract_documents d SET awaiting_decision = false, is_current = true
    WHERE d.id = v_upload.document_id;
    UPDATE app.uploads u
    SET decision = 'accepted', decided_by = v_actor, decided_at = now()
    WHERE u.id = p_upload_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'upload', p_upload_id::text,
        jsonb_build_object('contract_id', v_upload.target_contract_id,
                           'from_version', v_current, 'to_version', v_doc.version,
                           'own_upload', v_upload.uploaded_by = v_actor));
    RETURN 'ok';
END
$$;

-- Rejects an upload that waits for a decision, of any kind. The document is marked rejected
-- (time and actor): it can never become current, and its bytes may be uploaded again. For
-- 'new' and 'renewal' the waiting contract is archived as well. Nothing is deleted. Codes:
-- 'ok', 'denied:…', 'rejected:invalid_argument', 'rejected:not_found', 'rejected:not_waiting'.
CREATE FUNCTION authz.reject_upload(p_upload_id uuid, p_reason text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'upload.reject';
    v_actor uuid;
    v_upload record;
    v_denied text := authz._authorize(c_action, 'contract:assign_city', 'upload', p_upload_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_upload_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ('wrong_document', 'wrong_target', 'wrong_kind', 'unreadable',
                           'superseded', 'other') THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'upload', NULL);
    END IF;
    SELECT u.kind, u.uploaded_by, u.target_contract_id, u.contract_id, u.document_id
    INTO v_upload FROM app.uploads u WHERE u.id = p_upload_id;
    IF NOT FOUND
       OR (v_upload.target_contract_id IS NOT NULL
           AND NOT authz._can_read_contract(v_actor, v_upload.target_contract_id)) THEN
        RETURN authz._reject(c_action, 'not_found', 'upload', p_upload_id::text);
    END IF;
    IF v_upload.contract_id IS NULL THEN
        RETURN authz._reject(c_action, 'not_waiting', 'upload', p_upload_id::text);
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(5022, pg_catalog.hashtext(v_upload.contract_id::text));
    PERFORM 1 FROM app.uploads u WHERE u.id = p_upload_id FOR UPDATE;
    -- The rows of the contract that holds the document and of the target, in one order: the
    -- confirmation (authz.confirm_contract*) and authz.move_contract take the same row lock, so
    -- neither can finish between the checks below and the changes after them.
    PERFORM 1 FROM app.contracts c
    WHERE c.id IN (v_upload.contract_id, v_upload.target_contract_id)
    ORDER BY c.id
    FOR UPDATE;
    -- Again under the locks: a move could have taken the target out of the caller's reach.
    IF v_upload.target_contract_id IS NOT NULL
       AND NOT authz._can_read_contract(v_actor, v_upload.target_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'upload', p_upload_id::text);
    END IF;
    -- A contract confirmed meanwhile is not waiting any more: it is not archived here.
    IF (SELECT s.state FROM authz._upload_state(p_upload_id) s)
           IS DISTINCT FROM 'awaiting_confirmation' THEN
        RETURN authz._reject(c_action, 'not_waiting', 'upload', p_upload_id::text);
    END IF;
    UPDATE app.contract_documents d
    SET rejected_at = now(), rejected_by = v_actor, awaiting_decision = false, is_current = false
    WHERE d.id = v_upload.document_id;
    IF v_upload.kind <> 'version' THEN
        UPDATE app.contracts c
        SET archived = true, archived_at = now(), archived_by = v_actor
        WHERE c.id = v_upload.contract_id AND NOT c.archived;
    END IF;
    UPDATE app.uploads u
    SET status = 'rejected', reason_code = 'rejected_by_admin', rejected_at = now(),
        decision = 'rejected', decision_reason = p_reason, decided_by = v_actor,
        decided_at = now()
    WHERE u.id = p_upload_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', p_reason, 'upload', p_upload_id::text,
        jsonb_build_object('contract_id', v_upload.contract_id,
                           'archived', v_upload.kind <> 'version',
                           'own_upload', v_upload.uploaded_by = v_actor));
    RETURN 'ok';
END
$$;

-- The renewed contracts among those the caller can read, once a statement: the access rule of
-- authz.is_renewed (authz._can_read_contract), with the caller's permissions read once and
-- not once a row. A list uses  c.id IN (SELECT authz.renewed_contracts()).
CREATE FUNCTION authz.renewed_contracts() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    WITH me AS MATERIALIZED (
        SELECT a.id,
               authz._holds(a.id, 'contract:read_all') AS read_all,
               authz._holds(a.id, 'contract:archive') AS archive,
               authz._holds(a.id, 'contract:assign_city') AS assign_city
        FROM (SELECT authz._actor() AS id) a
        WHERE a.id IS NOT NULL
    )
    SELECT DISTINCT o.id
    FROM me
    JOIN app.contracts n ON n.renews_contract_id IS NOT NULL
                        AND n.number_confirmed_at IS NOT NULL AND NOT n.archived
    JOIN app.contracts o ON o.id = n.renews_contract_id
    WHERE me.read_all
       OR (o.archived AND me.archive)
       OR (NOT o.archived
           AND (o.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = me.id)
                OR (o.city_id = '00000000-0000-0000-0000-000000000001'::uuid
                    AND me.assign_city)))
$$;

-- authz.request_reprocess of 0015 with the rules of this migration. Which document:
--   1. the highest version that was not rejected, when it has no current run (it never loaded,
--      or loaded without searchable text) or its last finished job failed (the uploader was
--      told 'try_again_later'): processing it again is the repair;
--   2. otherwise the current version: a version that waits for the administrator's decision is
--      not what "process this contract again" means;
--   3. a contract without a current version: its highest version that is neither rejected nor
--      waiting.
-- The open job is looked for by document. A job that another transaction opened meanwhile is
-- 'no_change' as well.
CREATE OR REPLACE FUNCTION authz.request_reprocess(p_contract_id uuid, p_reason text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.reprocess';
    v_actor uuid;
    v_city uuid;
    v_archived boolean;
    v_document uuid;
    v_sha256 bytea;
    v_loaded boolean;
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
    -- Locked against a rejection of this version in another transaction.
    SELECT d.id, d.content_sha256, d.current_run_id IS NOT NULL
    INTO v_document, v_sha256, v_loaded
    FROM app.contract_documents d
    WHERE d.contract_id = p_contract_id AND d.rejected_at IS NULL
    ORDER BY d.version DESC
    LIMIT 1
    FOR SHARE;
    IF v_loaded
       AND coalesce((SELECT j.status NOT IN ('failed', 'dead', 'integrity_mismatch')
                     FROM app.ingestion_jobs j
                     WHERE j.document_id = v_document AND j.status NOT IN ('queued', 'running')
                     ORDER BY j.created_at DESC, j.id DESC
                     LIMIT 1), true) THEN
        -- It is loaded and its last finished job did not fail (a retry that is still open
        -- keeps rule 1, so a second request is 'no_change' and not a job for another
        -- version): the current version, or without one the highest that does not wait.
        SELECT d.id, d.content_sha256 INTO v_document, v_sha256
        FROM app.contract_documents d
        WHERE d.contract_id = p_contract_id AND d.rejected_at IS NULL AND NOT d.awaiting_decision
        ORDER BY d.is_current DESC, d.version DESC
        LIMIT 1
        FOR SHARE;
    END IF;
    IF v_document IS NULL THEN
        RETURN authz._reject(c_action, 'no_document', 'contract', p_contract_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.ingestion_jobs j
               WHERE j.document_id = v_document AND j.status IN ('queued', 'running')) THEN
        RETURN authz._reject(c_action, 'no_change', 'contract', p_contract_id::text);
    END IF;
    BEGIN
        INSERT INTO app.ingestion_jobs
            (contract_id, city_id, archived, document_id, content_sha256, kind, reason, submitted_by)
        VALUES (p_contract_id, v_city, false, v_document, v_sha256, 'reprocess', p_reason, v_actor)
        RETURNING id INTO v_job;
    EXCEPTION WHEN unique_violation THEN
        RETURN authz._reject(c_action, 'no_change', 'contract', p_contract_id::text);
    END;
    PERFORM authz._audit(v_actor, c_action, 'ok', p_reason, 'contract', p_contract_id::text,
                         jsonb_build_object('job_id', v_job));
    RETURN 'ok';
END
$$;

-- authz.request_page_image_backfill of 0035 with the open job looked for by document. Only
-- current documents are chosen, and a current document is neither waiting nor rejected.
CREATE OR REPLACE FUNCTION authz.request_page_image_backfill(p_limit integer) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.reprocess';
    v_actor uuid;
    v_queued integer;
    v_denied text := authz._authorize(c_action, 'contract:reprocess', 'contract', NULL);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN NULL;
    END IF;
    v_actor := authz._actor();
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 500 THEN
        PERFORM authz._reject(c_action, 'invalid_argument', 'contract', NULL);
        RETURN 0;
    END IF;
    -- One backfill request at a time: two could otherwise queue the same document twice.
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('contract.page_image_backfill'));
    WITH missing AS (
        SELECT d.id, d.contract_id, c.city_id, d.content_sha256
        FROM app.contract_documents d JOIN app.contracts c ON c.id = d.contract_id
        WHERE d.is_current AND d.rejected_at IS NULL AND NOT d.awaiting_decision
          AND NOT c.archived
          AND coalesce(d.page_count, 0) <> (SELECT count(*) FROM app.page_images i
                                            WHERE i.document_id = d.id
                                              AND i.contract_id = d.contract_id)
          AND NOT EXISTS (SELECT 1 FROM app.ingestion_jobs j
                          WHERE j.document_id = d.id
                            AND j.status IN ('queued', 'running'))
          AND authz._can_read_contract(v_actor, d.contract_id)
        ORDER BY d.created_at, d.id
        LIMIT p_limit
    ), queued AS (
        INSERT INTO app.ingestion_jobs
            (contract_id, city_id, archived, document_id, content_sha256, kind, reason,
             submitted_by)
        SELECT m.contract_id, m.city_id, false, m.id, m.content_sha256, 'reprocess',
               'page_images', v_actor
        FROM missing m
        -- Another transaction (authz.request_reprocess does not take the lock above) may open
        -- a job for the same document after this one looked: that document is skipped, and
        -- the rest of the batch is queued.
        ON CONFLICT (document_id) WHERE status IN ('queued', 'running') DO NOTHING
        RETURNING 1
    )
    SELECT count(*) INTO v_queued FROM queued;
    PERFORM authz._audit(v_actor, c_action, 'ok', 'page_images', NULL, NULL,
                         jsonb_build_object('queued', v_queued));
    RETURN v_queued;
END
$$;

REVOKE ALL ON FUNCTION
    authz._upload_state(uuid),
    authz._upload_limit(uuid, bigint),
    authz.upload_admission(bigint, text),
    authz.submit_upload(uuid, text, uuid, uuid, bytea, bigint, text),
    authz._own_uploads(uuid, integer, timestamptz, uuid),
    authz.list_uploads(integer, timestamptz, uuid),
    authz.get_upload(uuid),
    authz._upload_decisions(uuid),
    authz.list_upload_decisions(text, integer, timestamptz, uuid),
    authz.get_upload_decision(uuid),
    authz.accept_upload(uuid, integer),
    authz.reject_upload(uuid, text),
    authz.renewed_contracts()
FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    authz.upload_admission(bigint, text),
    authz.submit_upload(uuid, text, uuid, uuid, bytea, bigint, text),
    authz.list_uploads(integer, timestamptz, uuid),
    authz.get_upload(uuid),
    authz.list_upload_decisions(text, integer, timestamptz, uuid),
    authz.get_upload_decision(uuid),
    authz.accept_upload(uuid, integer),
    authz.reject_upload(uuid, text),
    authz.renewed_contracts()
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;

-- ================================================================ ingest functions
GRANT CREATE ON SCHEMA ingest TO lease_ingest_definer;
SET LOCAL ROLE lease_ingest_definer;

-- ingest._enqueue of 0034 with one change: a duplicate is a document with the same content
-- that was not rejected.
CREATE OR REPLACE FUNCTION ingest._enqueue(
    p_source_item_id text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea,
    p_is_version boolean, p_previous_etag text, p_showroom text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_contract uuid;
    v_city uuid;
    v_archived boolean;
    v_version integer;
    v_latest_etag text;
    v_document uuid;
    v_job uuid;
    v_code text;
    v_showroom text := CASE WHEN ingest._showroom_ok(p_showroom) THEN p_showroom END;
BEGIN
    IF p_source_item_id IS NULL OR char_length(p_source_item_id) NOT BETWEEN 1 AND 256
       OR p_source_etag IS NULL OR char_length(p_source_etag) NOT BETWEEN 1 AND 256
       OR p_source_path IS NULL OR char_length(p_source_path) NOT BETWEEN 1 AND 1024
       OR p_source_modified_at IS NULL
       OR p_source_modified_by IS NULL OR char_length(p_source_modified_by) NOT BETWEEN 1 AND 320
       OR p_content_sha256 IS NULL OR octet_length(p_content_sha256) <> 32
       OR (p_is_version AND (p_previous_etag IS NULL
                             OR char_length(p_previous_etag) NOT BETWEEN 1 AND 256)) THEN
        PERFORM ingest._fetch_audit('rejected', NULL, jsonb_build_object('code', 'invalid_argument'));
        RETURN 'rejected:invalid_argument';
    END IF;
    -- One registration at a time: the duplicate and version checks below must not race. The
    -- mover's ingest.store_upload takes the same lock.
    PERFORM pg_advisory_xact_lock(7203114003);

    SELECT d.id INTO v_document FROM app.contract_documents d
    WHERE d.content_sha256 = p_content_sha256 AND d.rejected_at IS NULL;
    IF v_document IS NOT NULL THEN
        PERFORM ingest._fetch_audit('ok', v_document, jsonb_build_object('code', 'duplicate'));
        RETURN 'duplicate';
    END IF;

    SELECT d.contract_id, d.version, d.source_etag INTO v_contract, v_version, v_latest_etag
    FROM app.contract_documents d
    WHERE d.source_item_id = p_source_item_id
    ORDER BY d.version DESC
    LIMIT 1;
    -- F-90. A new item must not exist yet; a version must name the eTag of the item's latest
    -- registered version. One answer for every mismatch: it does not tell which items exist.
    IF (NOT p_is_version AND v_contract IS NOT NULL)
       OR (p_is_version AND (v_contract IS NULL OR v_latest_etag <> p_previous_etag)) THEN
        PERFORM ingest._fetch_audit('rejected', NULL, jsonb_build_object('code', 'item_conflict'));
        RETURN 'rejected:item_conflict';
    END IF;
    IF v_contract IS NULL THEN
        INSERT INTO app.contracts (contract_number)
        VALUES ('DOC-' || upper(substr(encode(p_content_sha256, 'hex'), 1, 16)))
        RETURNING id INTO v_contract;
        v_version := 1;
        v_code := 'new_contract';
    ELSE
        -- The next number of the contract, whoever brought its versions (an upload may have
        -- added one since the item's latest).
        SELECT max(d.version) + 1 INTO v_version
        FROM app.contract_documents d WHERE d.contract_id = v_contract;
        v_code := 'new_version';
    END IF;

    -- As in 0023: a refused insert (the city or the archive flag changed meanwhile) is tried
    -- again with the values as they are now.
    FOR v_attempt IN 1..3 LOOP
        SELECT c.city_id, c.archived INTO v_city, v_archived FROM app.contracts c WHERE c.id = v_contract;
        BEGIN
            INSERT INTO app.contract_documents (contract_id, city_id, archived, version,
                source_item_id, source_etag, source_path, source_modified_at, source_modified_by,
                content_sha256, showroom_suggested)
            VALUES (v_contract, v_city, v_archived, v_version, p_source_item_id, p_source_etag,
                p_source_path, p_source_modified_at, p_source_modified_by, p_content_sha256,
                v_showroom)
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
        jsonb_build_object('code', v_code, 'version', v_version, 'job', v_job,
                           'showroom', CASE WHEN v_showroom IS NOT NULL THEN 'stored'
                                            WHEN p_showroom IS NULL THEN 'none'
                                            ELSE 'refused' END));
    RETURN v_code;
END
$$;

CREATE FUNCTION ingest._upload_audit(
    p_action text, p_outcome text, p_reason text, p_upload uuid, p_detail jsonb
) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    INSERT INTO app.audit_log (actor_user_id, action, outcome, reason_code, target_type, target_id, detail)
    VALUES (NULL, p_action, p_outcome, p_reason, 'upload', p_upload::text, p_detail)
$$;

-- The mover's ONE read: the uploads whose file it has to scan and move. No uploader, no city,
-- no target, no other status.
CREATE FUNCTION ingest.received_uploads()
    RETURNS TABLE (id uuid, content_sha256 bytea, byte_size bigint, created_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id, u.content_sha256, u.byte_size, u.created_at
    FROM app.uploads u
    WHERE u.status = 'received'
    ORDER BY u.created_at, u.id
$$;

-- The mover rejects a received upload: 'malware' (p_detail: the signature's name, a code of
-- the scanner), 'damaged' (a limit of the scanner), 'upload_again' (the file is gone, does not
-- match its row, or waited too long for a scan). Returns 'ok', 'rejected:invalid_argument', or
-- 'rejected:not_received'.
CREATE FUNCTION ingest.reject_upload(p_upload_id uuid, p_reason text, p_detail text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_upload_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ('malware', 'damaged', 'upload_again')
       OR (p_detail IS NOT NULL AND p_detail !~ '^[A-Za-z0-9._/-]{1,120}$') THEN
        PERFORM ingest._upload_audit('upload.scan', 'rejected', 'invalid_argument', NULL, NULL);
        RETURN 'rejected:invalid_argument';
    END IF;
    UPDATE app.uploads u
    SET status = 'rejected', reason_code = p_reason, rejected_at = now()
    WHERE u.id = p_upload_id AND u.status = 'received';
    IF NOT FOUND THEN
        PERFORM ingest._upload_audit('upload.scan', 'rejected', 'not_received', p_upload_id, NULL);
        RETURN 'rejected:not_received';
    END IF;
    PERFORM ingest._upload_audit('upload.scan', 'rejected', p_reason, p_upload_id,
        CASE WHEN p_detail IS NOT NULL THEN jsonb_build_object('scanner_code', p_detail) END);
    RETURN 'ok';
END
$$;

-- The mover stores a received upload whose file is in the store (named by its content hash):
-- the duplicate rule of design 2.4, then the document and its ONE job, in one transaction.
-- p_scan: 'ok' (the scanner said clean) or 'skipped' (development only; the mover refuses that
-- setting anywhere else). p_scanner: the scanner's version and signature date, for the audit.
-- Returns 'stored', 'duplicate', 'rejected:invalid_argument', 'rejected:not_received', or
-- 'rejected:target_gone' (the target was archived meanwhile; the upload is rejected with
-- 'upload_again').
CREATE FUNCTION ingest.store_upload(p_upload_id uuid, p_scan text, p_scanner text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_upload record;
    v_live record;
    v_job record;
    v_contract uuid;
    v_city uuid;
    v_archived boolean;
    v_version integer;
    v_document uuid;
    v_new_job uuid;
BEGIN
    IF p_upload_id IS NULL OR p_scan IS NULL OR p_scan NOT IN ('ok', 'skipped')
       OR (p_scanner IS NOT NULL AND p_scanner !~ '^[A-Za-z0-9 .:_/-]{1,120}$') THEN
        PERFORM ingest._upload_audit('upload.scan', 'rejected', 'invalid_argument', NULL, NULL);
        RETURN 'rejected:invalid_argument';
    END IF;
    -- The registration lock of ingest._enqueue: one new document at a time, from any source.
    PERFORM pg_advisory_xact_lock(7203114003);
    SELECT u.id, u.uploaded_by, u.kind, u.target_contract_id, u.content_sha256,
           u.showroom_suggested, u.created_at
    INTO v_upload
    FROM app.uploads u WHERE u.id = p_upload_id AND u.status = 'received' FOR UPDATE;
    IF NOT FOUND THEN
        PERFORM ingest._upload_audit('upload.scan', 'rejected', 'not_received', p_upload_id, NULL);
        RETURN 'rejected:not_received';
    END IF;
    -- A scan that was skipped is told apart in every audit row of it.
    PERFORM ingest._upload_audit('upload.scan', 'ok',
        CASE WHEN p_scan = 'skipped' THEN 'skipped' END, p_upload_id,
        CASE WHEN p_scanner IS NOT NULL THEN jsonb_build_object('scanner', p_scanner) END);

    SELECT d.id, d.current_run_id, d.attention, d.is_current INTO v_live
    FROM app.contract_documents d
    WHERE d.content_sha256 = v_upload.content_sha256 AND d.rejected_at IS NULL
    FOR UPDATE;
    IF FOUND THEN
        -- A document that an upload brought and whose processing failed for good, for the
        -- file itself, does not hold its bytes: it is marked rejected (no actor), and this
        -- upload goes on. Anything else with the same content is a duplicate.
        SELECT j.status, j.last_error_class INTO v_job
        FROM app.ingestion_jobs j
        WHERE j.document_id = v_live.id
        ORDER BY j.created_at DESC, j.id DESC
        LIMIT 1;
        -- Never the current version of a contract: a failed reprocess of a document that
        -- loaded before does not take it away, and the same bytes are a duplicate of it.
        IF NOT v_live.is_current
           AND EXISTS (SELECT 1 FROM app.uploads o WHERE o.document_id = v_live.id)
           AND ((v_job.status IN ('failed', 'dead', 'integrity_mismatch')
                 AND app.upload_reason(v_job.last_error_class) <> 'try_again_later')
                OR (v_job.status = 'succeeded' AND v_live.current_run_id IS NULL
                    AND app.upload_reason(coalesce(v_live.attention, 'no_searchable_text'))
                        <> 'try_again_later')) THEN
            UPDATE app.contract_documents d
            SET rejected_at = now(), awaiting_decision = false
            WHERE d.id = v_live.id;
        ELSE
            UPDATE app.uploads u
            SET status = 'rejected', reason_code = 'duplicate', rejected_at = now()
            WHERE u.id = p_upload_id;
            PERFORM ingest._upload_audit('upload.store', 'rejected', 'duplicate', p_upload_id, NULL);
            RETURN 'duplicate';
        END IF;
    END IF;

    IF v_upload.kind = 'version' THEN
        v_contract := v_upload.target_contract_id;
        IF EXISTS (SELECT 1 FROM app.contracts c WHERE c.id = v_contract AND c.archived) THEN
            UPDATE app.uploads u
            SET status = 'rejected', reason_code = 'upload_again', rejected_at = now()
            WHERE u.id = p_upload_id;
            PERFORM ingest._upload_audit('upload.store', 'rejected', 'target_gone', p_upload_id, NULL);
            RETURN 'rejected:target_gone';
        END IF;
        SELECT coalesce(max(d.version), 0) + 1 INTO v_version
        FROM app.contract_documents d WHERE d.contract_id = v_contract;
    ELSE
        -- A new contract in the reserved city, as for a file that sync brings. Its provisional
        -- number comes from the upload's ID: after a rejection the same bytes make a second
        -- contract, and the number is unique.
        INSERT INTO app.contracts (contract_number)
        VALUES ('DOC-' || upper(substr(replace(p_upload_id::text, '-', ''), 1, 16)))
        RETURNING id INTO v_contract;
        v_version := 1;
    END IF;

    FOR v_attempt IN 1..3 LOOP
        SELECT c.city_id, c.archived INTO v_city, v_archived FROM app.contracts c WHERE c.id = v_contract;
        BEGIN
            INSERT INTO app.contract_documents (contract_id, city_id, archived, version,
                source_item_id, source_etag, source_path, source_modified_at, source_modified_by,
                content_sha256, showroom_suggested, awaiting_decision)
            VALUES (v_contract, v_city, v_archived, v_version, 'upload:' || p_upload_id::text,
                p_upload_id::text, 'upload', v_upload.created_at, 'upload',
                v_upload.content_sha256, v_upload.showroom_suggested, v_upload.kind = 'version')
            RETURNING id INTO v_document;

            INSERT INTO app.ingestion_jobs (contract_id, city_id, archived, document_id,
                content_sha256, kind, submitted_by)
            VALUES (v_contract, v_city, v_archived, v_document, v_upload.content_sha256, 'upload',
                    v_upload.uploaded_by)
            RETURNING id INTO v_new_job;
            EXIT;
        EXCEPTION WHEN foreign_key_violation THEN
            IF v_attempt = 3 THEN
                RAISE;
            END IF;
        END;
    END LOOP;

    UPDATE app.uploads u
    SET status = 'stored', contract_id = v_contract, document_id = v_document,
        job_id = v_new_job, stored_at = now()
    WHERE u.id = p_upload_id;
    PERFORM ingest._upload_audit('upload.store', 'ok', NULL, p_upload_id,
        jsonb_build_object('kind', v_upload.kind, 'version', v_version, 'job', v_new_job));
    RETURN 'stored';
END
$$;

REVOKE ALL ON FUNCTION
    ingest._upload_audit(text, text, text, uuid, jsonb),
    ingest.received_uploads(),
    ingest.reject_upload(uuid, text, text),
    ingest.store_upload(uuid, text, text)
FROM PUBLIC;
-- The mover's whole reach in the database: these three functions.
GRANT EXECUTE ON FUNCTION
    ingest.received_uploads(),
    ingest.reject_upload(uuid, text, text),
    ingest.store_upload(uuid, text, text)
TO lease_mover_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA ingest FROM lease_ingest_definer;

-- ================================================================ the loader
-- The loader's two statements (retire the lower version; become current) test the marks of
-- this migration; it reads them with its existing SELECT on the table (0014).
