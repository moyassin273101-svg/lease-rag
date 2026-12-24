-- 0035 — Page images for the confirmation screen (F-141; docs/design/page-images-plan.md,
-- OPEN-30 decisions of 2026-12-24).
--
-- One row per page of a document version, with the picture of the page as Stage A rendered it
-- (150 dpi, 8-bit grayscale PNG) in a bytea column: row level security decides on the bytes
-- themselves, and no file path exists. A page image is as sensitive as the page (CLAUDE.md
-- rule 8): the lineage of app.contract_pages (contract, city, archived, document, page), the
-- same read policy for the runtime role, a job-scoped write for the loader, and it goes when
-- its page row goes (ON DELETE CASCADE). A city move or an archiving reaches it through the
-- composite foreign key to contracts (ON UPDATE CASCADE).
--
-- Decision 3: a contract whose current document has no image for every page cannot be
-- confirmed (city and number) and its terms cannot be confirmed or corrected:
-- 'rejected:no_page_images'. Additive: one table, two new functions, two functions of 0033
-- restated with that one check; nothing is dropped.

CREATE TABLE app.page_images (
    document_id  uuid        NOT NULL,
    page_number  integer     NOT NULL CHECK (page_number BETWEEN 1 AND 100),
    contract_id  uuid        NOT NULL,
    city_id      uuid        NOT NULL,
    archived     boolean     NOT NULL DEFAULT false,
    sha256       bytea       NOT NULL CHECK (octet_length(sha256) = 32),
    -- 4 MB per image (OPEN-30); the loader refuses a larger file before it reaches the table.
    byte_size    integer     NOT NULL CHECK (byte_size BETWEEN 1 AND 4194304),
    width        integer     NOT NULL CHECK (width BETWEEN 1 AND 4000),
    height       integer     NOT NULL CHECK (height BETWEEN 1 AND 4000),
    image        bytea       NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    -- Also the lookup by document, and the leading column of the document foreign key.
    CONSTRAINT page_images_pkey PRIMARY KEY (document_id, page_number),
    CONSTRAINT page_images_size CHECK (octet_length(image) = byte_size),
    CONSTRAINT page_images_png
        CHECK (substring(image FROM 1 FOR 8) = '\x89504e470d0a1a0a'::bytea),
    CONSTRAINT page_images_page_fkey FOREIGN KEY (document_id, page_number)
        REFERENCES app.contract_pages (document_id, page_number) ON DELETE CASCADE,
    CONSTRAINT page_images_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT page_images_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT
);
-- A PNG is compressed already: stored out of line as it is, without a second compression.
ALTER TABLE app.page_images ALTER COLUMN image SET STORAGE EXTERNAL;

-- Every foreign key and every column of the policies (CLAUDE.md rule 13). The primary key
-- serves the page and the document foreign keys.
CREATE INDEX page_images_contract_fkey_idx ON app.page_images (contract_id, city_id, archived);
CREATE INDEX page_images_city_id_idx ON app.page_images (city_id);
CREATE INDEX page_images_document_fkey_idx ON app.page_images (document_id, contract_id);

ALTER TABLE app.page_images ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.page_images FORCE ROW LEVEL SECURITY;

GRANT SELECT ON app.page_images TO lease_app_rw;
-- The loader writes images and never reads them back: no SELECT on the image column. The
-- columns it may read are those the insert's conflict rule compares.
GRANT SELECT (document_id, page_number, contract_id, sha256), INSERT,
      UPDATE (sha256, byte_size, width, height, image)
    ON app.page_images TO lease_ingest_rw;
-- The confirmation functions count the images of a document; they read no image.
GRANT SELECT (document_id, page_number, contract_id) ON app.page_images TO lease_authz_definer;

-- The text of contract_pages_app_select (migration 0014), on this table.
CREATE POLICY page_images_app_select ON app.page_images
    FOR SELECT TO lease_app_rw
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));

-- Only while the loader holds a running job for the contract (the texts of 0014 and 0022).
CREATE POLICY page_images_loader_select ON app.page_images
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = page_images.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY page_images_loader_insert ON app.page_images
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = page_images.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY page_images_loader_update ON app.page_images
    FOR UPDATE TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = page_images.contract_id AND j.status = 'running' AND j.lease_expires_at > now()))
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = page_images.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));

-- As contract_documents_authz_select (0014): only inside a function called by the runtime role.
CREATE POLICY page_images_authz_select ON app.page_images
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER'));

-- ================================================================ functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- True when the contract's current document has an image for every one of its pages.
CREATE FUNCTION authz._has_page_images(p_contract_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM app.contract_documents d
        WHERE d.contract_id = p_contract_id AND d.is_current AND d.page_count > 0
          AND d.page_count = (SELECT count(*) FROM app.page_images i
                              WHERE i.document_id = d.id AND i.contract_id = d.contract_id))
$$;

-- Backfill (design section 6): one 'reprocess' job for each current document, of a contract
-- the actor can read, that lacks page images and has no open job; oldest first, at most
-- p_limit. The loader renders the stored file again and stores the images. Returns how many
-- jobs were queued; NULL when the actor may not (the refusal is audited).
CREATE FUNCTION authz.request_page_image_backfill(p_limit integer) RETURNS integer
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
        WHERE d.is_current AND NOT c.archived
          AND coalesce(d.page_count, 0) <> (SELECT count(*) FROM app.page_images i
                                            WHERE i.document_id = d.id
                                              AND i.contract_id = d.contract_id)
          AND NOT EXISTS (SELECT 1 FROM app.ingestion_jobs j
                          WHERE j.content_sha256 = d.content_sha256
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
        -- a job for the same content after this one looked: that document is skipped, and
        -- the rest of the batch is queued.
        ON CONFLICT (content_sha256) WHERE status IN ('queued', 'running') DO NOTHING
        RETURNING 1
    )
    SELECT count(*) INTO v_queued FROM queued;
    PERFORM authz._audit(v_actor, c_action, 'ok', 'page_images', NULL, NULL,
                         jsonb_build_object('queued', v_queued));
    RETURN v_queued;
END
$$;

-- authz.confirm_contract of 0033 with one more refusal: 'no_page_images' (decision 3).
-- authz.confirm_renewal and authz.confirm_contract_with_terms call it and are unchanged.
CREATE OR REPLACE FUNCTION authz.confirm_contract(
    p_contract_id uuid, p_city_id uuid, p_contract_number text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.confirm';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_actor uuid;
    v_current uuid;
    v_archived boolean;
    v_old_number text;
    v_number text := btrim(p_contract_number);
    v_suggested uuid;
    v_denied text := authz._authorize(c_action, 'contract:assign_city', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_denied := authz._authorize(c_action, 'contract:confirm_terms', 'contract', p_contract_id::text);
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL OR p_city_id IS NULL OR v_number IS NULL
       OR char_length(v_number) NOT BETWEEN 1 AND 64
       OR v_number ~ '[[:cntrl:]]' OR v_number LIKE 'DOC-%' THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    SELECT c.city_id, c.archived, c.contract_number INTO v_current, v_archived, v_old_number
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- An unknown contract and one that already has a city get the same answer.
    IF v_current IS DISTINCT FROM c_unassigned THEN
        RETURN authz._reject(c_action, 'not_unassigned', 'contract', p_contract_id::text);
    END IF;
    IF v_archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
    END IF;
    -- F-141 (0035): nothing is confirmed that cannot be compared with the page itself.
    IF NOT authz._has_page_images(p_contract_id) THEN
        RETURN authz._reject(c_action, 'no_page_images', 'contract', p_contract_id::text);
    END IF;
    -- The city row is locked until the end of the transaction, so the city cannot be switched
    -- off between this check and the write (F-104).
    PERFORM 1 FROM app.cities c WHERE c.id = p_city_id FOR SHARE;
    IF NOT EXISTS (SELECT 1 FROM app.cities c
                   WHERE c.id = p_city_id AND NOT c.is_system AND c.is_active) THEN
        RETURN authz._reject(c_action, 'invalid_city', 'contract', p_contract_id::text);
    END IF;
    -- Any other contract, readable by the caller or not: the answer names none of them.
    IF EXISTS (SELECT 1 FROM app.contracts c
               WHERE c.contract_number = v_number AND c.id <> p_contract_id) THEN
        RETURN authz._reject(c_action, 'number_conflict', 'contract', p_contract_id::text);
    END IF;
    SELECT s.suggested_city_id INTO v_suggested
    FROM app.city_suggestions s
    WHERE s.contract_id = p_contract_id
    ORDER BY s.created_at DESC, s.id
    LIMIT 1;
    -- As in the queue: a suggestion of a city that is no longer active was not shown, so the
    -- audit row does not call the choice a confirmation or a correction of it.
    IF v_suggested IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM app.cities c WHERE c.id = v_suggested AND c.is_active) THEN
        v_suggested := NULL;
    END IF;
    BEGIN
        UPDATE app.contracts c
        SET city_id = p_city_id, contract_number = v_number,
            number_confirmed_at = now(), number_confirmed_by = v_actor
        WHERE c.id = p_contract_id;
    EXCEPTION WHEN unique_violation THEN
        -- Another transaction took the number between the check and the update.
        RETURN authz._reject(c_action, 'number_conflict', 'contract', p_contract_id::text);
    END;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'contract', p_contract_id::text,
        jsonb_build_object(
            'from_city_id', c_unassigned,
            'to_city_id', p_city_id,
            'suggestion', CASE WHEN v_suggested IS NULL THEN 'no_suggestion'
                               WHEN v_suggested = p_city_id THEN 'confirmed'
                               ELSE 'corrected' END,
            'from_number', v_old_number,
            'to_number', v_number));
    RETURN 'ok';
END
$$;

-- authz.confirm_contract_terms of 0033 with the same refusal.
CREATE OR REPLACE FUNCTION authz.confirm_contract_terms(
    p_contract_id uuid, p_terms jsonb, p_reason text, p_version text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.terms_confirm';
    v_actor uuid;
    v_row record;
    v_run uuid;
    v_problem text;
    v_reason text := NULLIF(btrim(p_reason), '');
    v_denied text := authz._authorize(c_action, 'contract:confirm_terms', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_contract_id IS NULL
       OR (v_reason IS NOT NULL AND (char_length(v_reason) NOT BETWEEN 3 AND 300
                                     OR v_reason ~ '[[:cntrl:]]')) THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    v_problem := authz._terms_problem(p_terms);
    IF v_problem IS NOT NULL THEN
        RETURN authz._reject(c_action, v_problem, 'contract', p_contract_id::text);
    END IF;
    -- Missing and unreadable get the same answer; nothing is locked for a caller who cannot
    -- read the contract.
    IF NOT authz._can_read_contract(v_actor, p_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'contract', p_contract_id::text);
    END IF;
    SELECT c.archived, c.number_confirmed_at, c.terms_confirmed_at INTO v_row
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    -- Again under the lock: a move could have taken the contract out of the caller's reach.
    IF NOT authz._can_read_contract(v_actor, p_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'contract', p_contract_id::text);
    END IF;
    IF v_row.archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_contract_id::text);
    END IF;
    IF v_row.number_confirmed_at IS NULL THEN
        -- A waiting contract gets its terms with its city and number, in one step.
        RETURN authz._reject(c_action, 'not_confirmed', 'contract', p_contract_id::text);
    END IF;
    -- F-141 (0035): nothing is confirmed that cannot be compared with the page itself.
    IF NOT authz._has_page_images(p_contract_id) THEN
        RETURN authz._reject(c_action, 'no_page_images', 'contract', p_contract_id::text);
    END IF;
    -- The state the administrator saw must be the state now: the same current run and the same
    -- last confirmation (the row is locked; the run is read once and recorded as it is here).
    SELECT d.current_run_id INTO v_run
    FROM app.contract_documents d WHERE d.contract_id = p_contract_id AND d.is_current;
    IF p_version IS DISTINCT FROM
       authz._terms_version(p_contract_id, v_run, v_row.terms_confirmed_at) THEN
        RETURN authz._reject(c_action, 'stale', 'contract', p_contract_id::text);
    END IF;
    -- Changing a confirmed value needs a reason (decision 1). Confirming for the first time, or
    -- keeping the confirmed values after a review, does not.
    IF v_row.terms_confirmed_at IS NOT NULL AND v_reason IS NULL
       AND authz._terms_of(p_contract_id) IS DISTINCT FROM jsonb_build_object(
            'start_date', authz._iso_date(p_terms ->> 'start_date'),
            'end_date', authz._iso_date(p_terms ->> 'end_date'),
            'annual_rent', (p_terms ->> 'annual_rent')::numeric,
            'start_hijri', p_terms ->> 'start_hijri', 'end_hijri', p_terms ->> 'end_hijri',
            'end_not_stated', (p_terms -> 'end_not_stated')::boolean,
            'rent_not_stated', (p_terms -> 'rent_not_stated')::boolean) THEN
        RETURN authz._reject(c_action, 'reason_required', 'contract', p_contract_id::text);
    END IF;
    PERFORM authz._write_terms(v_actor, p_contract_id, p_terms, c_action, v_reason, v_run);
    RETURN 'ok';
END
$$;

REVOKE ALL ON FUNCTION
    authz._has_page_images(uuid),
    authz.request_page_image_backfill(integer)
FROM PUBLIC;
GRANT EXECUTE ON FUNCTION authz.request_page_image_backfill(integer) TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
