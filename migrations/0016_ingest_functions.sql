-- 0016 — the loader's job life cycle (ARCH-9). Design: docs/design/phase3b-plan.md section 8.4.
--
-- SECURITY DEFINER, owned by the NOLOGIN role lease_ingest_definer, pinned search_path,
-- EXECUTE only for lease_ingest_rw. These functions change job state only and read no contract
-- data: the loader reaches contract data only through the JOB_SCOPED policies (0014), as the
-- service principal. The worker label is a record of which process holds the claim, not a
-- security boundary (all workers run as the same principal).
--
-- Statuses: queued -> running -> succeeded | failed | integrity_mismatch | dead, and
-- running -> queued again for a retryable failure while attempts remain.

GRANT CREATE ON SCHEMA ingest TO lease_ingest_definer;
SET LOCAL ROLE lease_ingest_definer;

CREATE FUNCTION ingest._audit(p_action text, p_outcome text, p_job uuid, p_detail jsonb) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    INSERT INTO app.audit_log (actor_user_id, action, outcome, target_type, target_id, detail)
    VALUES (NULL, p_action, p_outcome, 'ingestion_job', p_job::text, p_detail)
$$;

CREATE FUNCTION ingest._check_worker(p_worker text, p_lease_seconds integer) RETURNS void
    LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_worker IS NULL OR p_worker !~ '^[A-Za-z0-9._:-]{1,64}$'
       OR p_lease_seconds IS NULL OR p_lease_seconds NOT BETWEEN 30 AND 3600 THEN
        RAISE EXCEPTION 'invalid worker arguments' USING ERRCODE = '22023';
    END IF;
END
$$;

-- Claims the oldest available job: a queued one whose back-off has passed, or a running one
-- whose lease expired (its worker died). A job without attempts left becomes 'dead' instead and
-- the next one is tried. Returns the job ID, or NULL when there is nothing to do.
CREATE FUNCTION ingest.claim_job(p_worker text, p_lease_seconds integer) RETURNS uuid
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

-- Extends the lease of the worker's own running job whose lease has not expired yet.
CREATE FUNCTION ingest.heartbeat_job(p_job uuid, p_worker text, p_lease_seconds integer) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    PERFORM ingest._check_worker(p_worker, p_lease_seconds);
    UPDATE app.ingestion_jobs j
    SET lease_expires_at = now() + make_interval(secs => p_lease_seconds), updated_at = now()
    WHERE j.id = p_job AND j.status = 'running' AND j.claimed_by = p_worker
      AND j.lease_expires_at > now();
    RETURN FOUND;
END
$$;

CREATE FUNCTION ingest.finish_job(p_job uuid, p_worker text) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    PERFORM ingest._check_worker(p_worker, 30);
    UPDATE app.ingestion_jobs j
    SET status = 'succeeded', claimed_by = NULL, lease_expires_at = NULL, updated_at = now()
    WHERE j.id = p_job AND j.status = 'running' AND j.claimed_by = p_worker
      AND j.lease_expires_at > now();
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    PERFORM ingest._audit('job.finish', 'ok', p_job, NULL);
    RETURN true;
END
$$;

-- Ends the worker's own running job after a failure. 'integrity_mismatch' (page counts of the
-- Stage A steps differ, T22) and non-retryable failures are final; a retryable failure goes back
-- to the queue with an exponential back-off until the attempts are used up ('dead'). Returns the
-- new status, or NULL when the job is not the worker's live job.
CREATE FUNCTION ingest.fail_job(p_job uuid, p_worker text, p_error_class text, p_retryable boolean) RETURNS text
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
    PERFORM ingest._audit('job.fail', 'failed', p_job,
                          jsonb_build_object('status', v_status, 'error_class', p_error_class));
    RETURN v_status;
END
$$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA ingest FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    ingest.claim_job(text, integer),
    ingest.heartbeat_job(uuid, text, integer),
    ingest.finish_job(uuid, text),
    ingest.fail_job(uuid, text, text, boolean)
TO lease_ingest_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA ingest FROM lease_ingest_definer;
