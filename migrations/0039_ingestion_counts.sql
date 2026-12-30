-- 0039 — Counts for the monitoring (docs/design/deployment-plan.md section 11).
--
-- The host's monitoring script reports how many documents failed or died in ingestion, how many
-- versions need attention, and the size of the page pictures. The maintenance login could read
-- none of it. This adds ONE function that returns four numbers. The login still reads no table:
-- the definer role gets the few columns the counts need, never a contract number, a file name,
-- a hash, a text or a picture, and only for a caller of the maintenance login.
--
-- Additive: three column grants, three policies, one function.

GRANT SELECT (id, document_id, status, created_at) ON app.ingestion_jobs TO lease_maint_definer;
GRANT SELECT (contract_id, version, is_current, attention) ON app.contract_documents
    TO lease_maint_definer;
GRANT SELECT (byte_size) ON app.page_images TO lease_maint_definer;

CREATE POLICY ingestion_jobs_maint_select ON app.ingestion_jobs
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER'));
CREATE POLICY contract_documents_maint_select ON app.contract_documents
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER'));
CREATE POLICY page_images_maint_select ON app.page_images
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER'));

GRANT CREATE ON SCHEMA maint TO lease_maint_definer;
SET LOCAL ROLE lease_maint_definer;

-- A document counts by its LATEST job, so an alarm ends when a new run of it succeeds. A version
-- needs attention as on the administrators' list: marked, and not below the current version.
CREATE FUNCTION maint.ingestion_counts() RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    WITH latest AS (
        SELECT DISTINCT ON (j.document_id) j.status
        FROM app.ingestion_jobs j
        ORDER BY j.document_id, j.created_at DESC, j.id
    )
    SELECT jsonb_build_object(
        'jobs_dead', (SELECT count(*) FROM latest WHERE status = 'dead'),
        'jobs_failed', (SELECT count(*) FROM latest WHERE status IN ('failed', 'integrity_mismatch')),
        'versions_attention', (
            SELECT count(*) FROM app.contract_documents d
            WHERE d.attention IS NOT NULL
              AND d.version >= COALESCE((SELECT o.version FROM app.contract_documents o
                                         WHERE o.contract_id = d.contract_id AND o.is_current), 0)),
        'page_image_bytes', (SELECT COALESCE(sum(i.byte_size), 0) FROM app.page_images i))
$$;

REVOKE ALL ON FUNCTION maint.ingestion_counts() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION maint.ingestion_counts() TO lease_maint_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA maint FROM lease_maint_definer;
