-- Phase 5b (P-15), F-90: a file is registered either as a NEW source item or as a new version
-- of an item whose current state the caller can name. Before, any file registered under an
-- existing item ID became a version of that item's contract (and took its city).
-- docs/design/phase5b-plan.md section 4.
--
--   ingest.enqueue_document(...)                 new item; an existing item ID is refused
--   ingest.enqueue_version(..., p_previous_etag) next version; the eTag of the item's latest
--                                                registered version must match
--
-- Codes of both: 'new_contract' / 'new_version', 'duplicate', 'rejected:invalid_argument',
-- 'rejected:item_conflict'. Nothing is dropped: enqueue_document keeps its signature and grant.

-- The version check reads the latest eTag of the item.
GRANT SELECT (source_etag) ON app.contract_documents TO lease_ingest_definer;

GRANT CREATE ON SCHEMA ingest TO lease_ingest_definer;
SET LOCAL ROLE lease_ingest_definer;

-- The body of enqueue_document as in 0019, with the item check. Not callable by any login.
CREATE FUNCTION ingest._enqueue(
    p_source_item_id text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea,
    p_is_version boolean, p_previous_etag text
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
    -- One registration at a time: the duplicate and version checks below must not race.
    PERFORM pg_advisory_xact_lock(7203114003);

    SELECT d.id INTO v_document FROM app.contract_documents d WHERE d.content_sha256 = p_content_sha256;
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

CREATE OR REPLACE FUNCTION ingest.enqueue_document(
    p_source_item_id text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea
) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ingest._enqueue(p_source_item_id, p_source_etag, p_source_path, p_source_modified_at,
                           p_source_modified_by, p_content_sha256, false, NULL)
$$;

CREATE FUNCTION ingest.enqueue_version(
    p_source_item_id text, p_previous_etag text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea
) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ingest._enqueue(p_source_item_id, p_source_etag, p_source_path, p_source_modified_at,
                           p_source_modified_by, p_content_sha256, true, p_previous_etag)
$$;

REVOKE ALL ON FUNCTION ingest._enqueue(text, text, text, timestamptz, text, bytea, boolean, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION ingest.enqueue_version(text, text, text, text, timestamptz, text, bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ingest.enqueue_version(text, text, text, text, timestamptz, text, bytea) TO lease_fetch_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA ingest FROM lease_ingest_definer;
