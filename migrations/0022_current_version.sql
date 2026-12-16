-- Phase 5b (P-15): which document version and which extraction run are current (F-97, F-88),
-- the "needs attention" mark of a version, and page rows that follow the current run (F-89).
-- docs/design/phase5b-plan.md section 3.
--
-- Nothing is dropped and no row is deleted. lease_app_rw gets no new grant: it reads the new
-- columns through its existing SELECT on contract_documents and the city policy.

-- ================================================================ columns
-- The target of the composite foreign key below: a current run is a run of that document.
ALTER TABLE app.extraction_runs
    ADD CONSTRAINT extraction_runs_id_document_key UNIQUE (id, document_id);

ALTER TABLE app.contract_documents
    ADD COLUMN current_run_id uuid,
    ADD COLUMN is_current     boolean NOT NULL DEFAULT false,
    ADD COLUMN attention      text CHECK (attention ~ '^[a-z][a-z0-9_]{1,40}$'),
    ADD COLUMN attention_at   timestamptz,
    ADD CONSTRAINT contract_documents_current_run_fkey FOREIGN KEY (current_run_id, id)
        REFERENCES app.extraction_runs (id, document_id) ON DELETE RESTRICT,
    ADD CONSTRAINT contract_documents_current_has_run
        CHECK (NOT is_current OR current_run_id IS NOT NULL),
    ADD CONSTRAINT contract_documents_attention_complete
        CHECK ((attention IS NULL) = (attention_at IS NULL));

-- At most one current version per contract.
CREATE UNIQUE INDEX contract_documents_one_current_key
    ON app.contract_documents (contract_id) WHERE is_current;
-- The foreign key above.
CREATE INDEX contract_documents_current_run_id_idx
    ON app.contract_documents (current_run_id) WHERE current_run_id IS NOT NULL;
-- The administrator's queue reads the marked versions, oldest first.
CREATE INDEX contract_documents_attention_idx
    ON app.contract_documents (attention_at) WHERE attention IS NOT NULL;

-- ================================================================ guard
-- Whoever writes: a run becomes current only if it succeeded and wrote searchable text, and a
-- current run is replaced, never removed. Runs with the rights of the writer (no SECURITY
-- DEFINER): the loader sees the runs and chunks of its job's contract.
CREATE FUNCTION app.contract_documents_guard_current() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF NEW.current_run_id IS NULL THEN
        IF OLD.current_run_id IS NOT NULL THEN
            RAISE EXCEPTION 'a current run is replaced, not removed' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.current_run_id IS DISTINCT FROM OLD.current_run_id
       AND (NOT EXISTS (SELECT 1 FROM app.extraction_runs r
                        WHERE r.id = NEW.current_run_id AND r.document_id = NEW.id
                          AND r.status = 'succeeded')
            OR NOT EXISTS (SELECT 1 FROM app.contract_chunks ch
                           WHERE ch.extraction_run_id = NEW.current_run_id
                             AND ch.document_id = NEW.id AND ch.search_text <> '')) THEN
        RAISE EXCEPTION 'a run without searchable text cannot be current' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION app.contract_documents_guard_current() FROM PUBLIC;
CREATE TRIGGER contract_documents_guard_current
    BEFORE UPDATE OF current_run_id ON app.contract_documents
    FOR EACH ROW EXECUTE FUNCTION app.contract_documents_guard_current();

-- ================================================================ loader privileges
-- The loader sets the current run and version, and the attention mark of a run without text, in
-- the transaction that writes the chunks. Its existing UPDATE policy (job-scoped) applies.
GRANT UPDATE (current_run_id, is_current, attention, attention_at)
    ON app.contract_documents TO lease_ingest_rw;

-- F-89: the page rows of a version follow its current run.
GRANT UPDATE (text_source, ocr_confidence) ON app.contract_pages TO lease_ingest_rw;
CREATE POLICY contract_pages_loader_update ON app.contract_pages
    FOR UPDATE TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_pages.contract_id AND j.status = 'running' AND j.lease_expires_at > now()))
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = contract_pages.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- ================================================================ job functions (attention)
-- fail_job and claim_job mark the document version when its job ends for good. They run as
-- lease_ingest_definer; the policies are reachable only from the loader login.
GRANT UPDATE (attention, attention_at) ON app.contract_documents TO lease_ingest_definer;
CREATE POLICY contract_documents_ingestfn_select ON app.contract_documents
    FOR SELECT TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER'));
CREATE POLICY contract_documents_ingestfn_update ON app.contract_documents
    FOR UPDATE TO lease_ingest_definer
    USING (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER'))
    WITH CHECK (pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER'));

GRANT CREATE ON SCHEMA ingest TO lease_ingest_definer;
SET LOCAL ROLE lease_ingest_definer;

-- As in 0016, plus: a job that becomes 'dead' marks its document version.
CREATE OR REPLACE FUNCTION ingest.claim_job(p_worker text, p_lease_seconds integer) RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_job uuid;
    v_attempts integer;
    v_max integer;
BEGIN
    PERFORM ingest._check_worker(p_worker, p_lease_seconds);
    LOOP
        SELECT j.id, j.attempts, j.max_attempts INTO v_job, v_attempts, v_max
        FROM app.ingestion_jobs j
        WHERE (j.status = 'queued' AND j.available_at <= now())
           OR (j.status = 'running' AND j.lease_expires_at <= now())
        ORDER BY j.available_at, j.created_at
        LIMIT 1
        FOR UPDATE SKIP LOCKED;
        IF v_job IS NULL THEN
            RETURN NULL;
        END IF;
        IF v_attempts >= v_max THEN
            UPDATE app.ingestion_jobs j
            SET status = 'dead', claimed_by = NULL, lease_expires_at = NULL,
                last_error_class = coalesce(j.last_error_class, 'lease_expired'), updated_at = now()
            WHERE j.id = v_job;
            UPDATE app.contract_documents d
            SET attention = j.last_error_class, attention_at = now()
            FROM app.ingestion_jobs j
            WHERE j.id = v_job AND d.id = j.document_id;
            PERFORM ingest._audit('job.dead', 'failed', v_job,
                                  jsonb_build_object('attempts', v_attempts));
            v_job := NULL;
            CONTINUE;
        END IF;
        UPDATE app.ingestion_jobs j
        SET status = 'running', claimed_by = p_worker,
            lease_expires_at = now() + make_interval(secs => p_lease_seconds),
            attempts = j.attempts + 1, updated_at = now()
        WHERE j.id = v_job;
        PERFORM ingest._audit('job.claim', 'ok', v_job,
                              jsonb_build_object('worker', p_worker, 'attempt', v_attempts + 1));
        RETURN v_job;
    END LOOP;
END
$$;

-- As in 0016, plus: a final status marks the job's document version with the error class.
CREATE OR REPLACE FUNCTION ingest.fail_job(p_job uuid, p_worker text, p_error_class text, p_retryable boolean) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_attempts integer;
    v_max integer;
    v_status text;
BEGIN
    PERFORM ingest._check_worker(p_worker, 30);
    IF p_error_class IS NULL OR p_error_class !~ '^[a-z][a-z0-9_]{1,40}$' OR p_retryable IS NULL THEN
        RAISE EXCEPTION 'invalid failure arguments' USING ERRCODE = '22023';
    END IF;
    SELECT j.attempts, j.max_attempts INTO v_attempts, v_max
    FROM app.ingestion_jobs j
    WHERE j.id = p_job AND j.status = 'running' AND j.claimed_by = p_worker
      AND j.lease_expires_at > now()
    FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    v_status := CASE
        WHEN p_error_class = 'integrity_mismatch' THEN 'integrity_mismatch'
        WHEN NOT p_retryable THEN 'failed'
        WHEN v_attempts >= v_max THEN 'dead'
        ELSE 'queued'
    END;
    UPDATE app.ingestion_jobs j
    SET status = v_status, claimed_by = NULL, lease_expires_at = NULL,
        last_error_class = p_error_class,
        available_at = CASE WHEN v_status = 'queued'
                            THEN now() + least(make_interval(secs => 60 * power(2, v_attempts)),
                                               interval '1 hour')
                            ELSE j.available_at END,
        updated_at = now()
    WHERE j.id = p_job;
    IF v_status <> 'queued' THEN
        UPDATE app.contract_documents d
        SET attention = p_error_class, attention_at = now()
        FROM app.ingestion_jobs j
        WHERE j.id = p_job AND d.id = j.document_id;
    END IF;
    PERFORM ingest._audit('job.fail', 'failed', p_job,
                          jsonb_build_object('status', v_status, 'error_class', p_error_class));
    RETURN v_status;
END
$$;

-- ingest.finish_job (0016) with one change: the lease is checked against the wall clock. now()
-- is the start of the load's transaction, so a load that waited for the contract's lock (or ran
-- long) could finish after its lease ended and still be accepted. A late finish answers false;
-- the loader then rolls the whole load back ("lease_lost").
CREATE OR REPLACE FUNCTION ingest.finish_job(p_job uuid, p_worker text) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    PERFORM ingest._check_worker(p_worker, 30);
    UPDATE app.ingestion_jobs j
    SET status = 'succeeded', claimed_by = NULL, lease_expires_at = NULL, updated_at = now()
    WHERE j.id = p_job AND j.status = 'running' AND j.claimed_by = p_worker
      AND j.lease_expires_at > clock_timestamp();
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    PERFORM ingest._audit('job.finish', 'ok', p_job, NULL);
    RETURN true;
END
$$;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA ingest FROM lease_ingest_definer;

-- ================================================================ existing rows
-- Nothing is set here: rows that exist get their current run and version from the deployment
-- step  python -m lease_rag.infrastructure.backfill_search_text  (run after this migration; it
-- also fills the search text of chunks written before 0020). Only development databases exist.
