-- P-22 (OPEN-27): the showroom name of a contract.
--
-- The file name of an incoming PDF is the showroom name. The registration functions store the
-- normalized name of each document version as a suggestion; the administrator confirms or
-- corrects it in the confirmation step of P-21, and only that step writes the contract's name.
-- The file name is never part of a storage path. Additive: three columns, two checks, function
-- overloads; nothing is dropped.
--
-- Decisions (OPEN-27, project lead and Architect, 2026-12-23):
--   1. Free text per contract; no table of showrooms.
--   2. The showroom never suggests the city.
--   3. A new version under a different file name keeps the confirmed name; the review state is
--      derived at read time (the current document's suggestion differs from the name and from
--      the suggestion the terms were confirmed beside, app.contracts.showroom_seen).
--   4. City readers see the name: it is a column of app.contracts and follows its policy.
--
-- Not added (rule 13): a stored match key and its index. The chat filter is a "contains" match
-- over at most the contracts the caller can read; no btree serves it, and no plan asks for one.

-- ================================================================ columns
-- A stored name: 1 to 120 characters, trimmed, single spaces, Unicode NFC, and none of: the
-- control characters (Cc), the format characters (Cf: the bidirectional overrides, zero-width
-- characters, the Arabic number signs), the private-use characters (Co), a space other than
-- U+0020, tatweel, a path separator. This is what domain/showroom.py can return, so a direct
-- call of the registration functions stores nothing the application would not. One difference
-- stays: the application also refuses unassigned characters (Cn), which depend on the Unicode
-- version and are not listed here. tests/unit/test_showroom_name.py compares the two rules
-- character by character; the four copies of the list below must stay the same.
ALTER TABLE app.contract_documents
    ADD COLUMN showroom_suggested text,
    ADD CONSTRAINT contract_documents_showroom_suggested_clean CHECK (
        showroom_suggested IS NULL
        OR (char_length(showroom_suggested) BETWEEN 1 AND 120
            AND showroom_suggested = btrim(showroom_suggested)
            AND showroom_suggested !~ '  '
            AND showroom_suggested IS NFC NORMALIZED
            AND showroom_suggested !~ '[\u0001-\u001F\u007F-\u00A0\u00AD\u0600-\u0605\u061C\u0640\u06DD\u070F\u0890\u0891\u08E2\u1680\u180E\u2000-\u200F\u2028-\u202F\u205F-\u206F\u3000\uE000-\uF8FF\uFEFF\uFFF9-\uFFFB\U000110BD\U000110CD\U00013430-\U0001343F\U0001BCA0-\U0001BCA3\U0001D173-\U0001D17A\U000E0001\U000E0020-\U000E007F\U000F0000-\U000FFFFD\U00100000-\U0010FFFD/\\]'));

ALTER TABLE app.contracts
    ADD COLUMN showroom_name text,
    ADD CONSTRAINT contracts_showroom_name_clean CHECK (
        showroom_name IS NULL
        OR (char_length(showroom_name) BETWEEN 1 AND 120
            AND showroom_name = btrim(showroom_name)
            AND showroom_name !~ '  '
            AND showroom_name IS NFC NORMALIZED
            AND showroom_name !~ '[\u0001-\u001F\u007F-\u00A0\u00AD\u0600-\u0605\u061C\u0640\u06DD\u070F\u0890\u0891\u08E2\u1680\u180E\u2000-\u200F\u2028-\u202F\u205F-\u206F\u3000\uE000-\uF8FF\uFEFF\uFFF9-\uFFFB\U000110BD\U000110CD\U00013430-\U0001343F\U0001BCA0-\U0001BCA3\U0001D173-\U0001D17A\U000E0001\U000E0020-\U000E007F\U000F0000-\U000FFFFD\U00100000-\U0010FFFD/\\]'));

-- The suggestion of the current document when the terms were last confirmed: what the
-- administrator saw beside the name. The review state compares a later version's suggestion
-- with it. Written only by authz._write_terms, from a value the check above already accepted.
ALTER TABLE app.contracts ADD COLUMN showroom_seen text;

-- ================================================================ privileges of the definers
-- Only the registration functions write the suggestion; only the confirmation functions write
-- the name. lease_app, the loader and the fetcher login get no new write.
GRANT INSERT (showroom_suggested) ON app.contract_documents TO lease_ingest_definer;
GRANT UPDATE (showroom_name, showroom_seen) ON app.contracts TO lease_authz_definer;

-- ================================================================ registration
GRANT CREATE ON SCHEMA ingest TO lease_ingest_definer;
SET LOCAL ROLE lease_ingest_definer;

-- True for a name the columns above accept. The same rule as the checks, in one place for the
-- functions.
CREATE FUNCTION ingest._showroom_ok(p_name text) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT p_name IS NOT NULL
       AND char_length(p_name) BETWEEN 1 AND 120
       AND p_name = btrim(p_name)
       AND p_name !~ '  '
       AND p_name IS NFC NORMALIZED
       AND p_name !~ '[\u0001-\u001F\u007F-\u00A0\u00AD\u0600-\u0605\u061C\u0640\u06DD\u070F\u0890\u0891\u08E2\u1680\u180E\u2000-\u200F\u2028-\u202F\u205F-\u206F\u3000\uE000-\uF8FF\uFEFF\uFFF9-\uFFFB\U000110BD\U000110CD\U00013430-\U0001343F\U0001BCA0-\U0001BCA3\U0001D173-\U0001D17A\U000E0001\U000E0020-\U000E007F\U000F0000-\U000FFFFD\U00100000-\U0010FFFD/\\]'
$$;

-- ingest._enqueue of 0023 with the showroom suggestion. A name the table would refuse is not
-- stored and does not stop the registration: the audit row says so by a flag, never by the text.
CREATE FUNCTION ingest._enqueue(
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

-- The body of 0023 now lives in the function above; the old internal function passes no name.
CREATE OR REPLACE FUNCTION ingest._enqueue(
    p_source_item_id text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea,
    p_is_version boolean, p_previous_etag text
) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ingest._enqueue(p_source_item_id, p_source_etag, p_source_path, p_source_modified_at,
                           p_source_modified_by, p_content_sha256, p_is_version, p_previous_etag,
                           NULL)
$$;

-- The two registration functions with the showroom name as the last argument. The functions of
-- 0023 without it stay (nothing is dropped) and register a document with no suggestion.
CREATE FUNCTION ingest.enqueue_document(
    p_source_item_id text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea,
    p_showroom text
) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ingest._enqueue(p_source_item_id, p_source_etag, p_source_path, p_source_modified_at,
                           p_source_modified_by, p_content_sha256, false, NULL, p_showroom)
$$;

CREATE FUNCTION ingest.enqueue_version(
    p_source_item_id text, p_previous_etag text, p_source_etag text, p_source_path text,
    p_source_modified_at timestamptz, p_source_modified_by text, p_content_sha256 bytea,
    p_showroom text
) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ingest._enqueue(p_source_item_id, p_source_etag, p_source_path, p_source_modified_at,
                           p_source_modified_by, p_content_sha256, true, p_previous_etag,
                           p_showroom)
$$;

REVOKE ALL ON FUNCTION ingest._showroom_ok(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION ingest._enqueue(text, text, text, timestamptz, text, bytea, boolean, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION ingest.enqueue_document(text, text, text, timestamptz, text, bytea, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION ingest.enqueue_version(text, text, text, text, timestamptz, text, bytea, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ingest.enqueue_document(text, text, text, timestamptz, text, bytea, text) TO lease_fetch_x;
GRANT EXECUTE ON FUNCTION ingest.enqueue_version(text, text, text, text, timestamptz, text, bytea, text) TO lease_fetch_x;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA ingest FROM lease_ingest_definer;

-- ================================================================ confirmation
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- The rule of the column checks, for the functions below.
CREATE FUNCTION authz._showroom_ok(p_name text) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT p_name IS NOT NULL
       AND char_length(p_name) BETWEEN 1 AND 120
       AND p_name = btrim(p_name)
       AND p_name !~ '  '
       AND p_name IS NFC NORMALIZED
       AND p_name !~ '[\u0001-\u001F\u007F-\u00A0\u00AD\u0600-\u0605\u061C\u0640\u06DD\u070F\u0890\u0891\u08E2\u1680\u180E\u2000-\u200F\u2028-\u202F\u205F-\u206F\u3000\uE000-\uF8FF\uFEFF\uFFF9-\uFFFB\U000110BD\U000110CD\U00013430-\U0001343F\U0001BCA0-\U0001BCA3\U0001D173-\U0001D17A\U000E0001\U000E0020-\U000E007F\U000F0000-\U000FFFFD\U00100000-\U0010FFFD/\\]'
$$;

-- authz._terms_problem of 0033 with one more, optional key: showroom_name (text or null). A
-- name the column would refuse is 'invalid_showroom'. Everything else is as 0033.
-- p_terms: the seven keys of 0033, and optionally showroom_name.
CREATE OR REPLACE FUNCTION authz._terms_problem(p_terms jsonb) RETURNS text
    LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_keys CONSTANT text[] := ARRAY['annual_rent', 'end_date', 'end_hijri', 'end_not_stated',
                                    'rent_not_stated', 'start_date', 'start_hijri'];
    c_hijri CONSTANT text := '^1[3-5][0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|30)$';
    v_keys text[];
    v_start date;
    v_end date;
    v_rent numeric;
    v_key text;
BEGIN
    IF p_terms IS NULL OR jsonb_typeof(p_terms) <> 'object' THEN
        RETURN 'invalid_terms';
    END IF;
    -- showroom_name is optional: absent leaves the contract's name as it is; null clears it.
    SELECT array_agg(k ORDER BY k) INTO v_keys
    FROM jsonb_object_keys(p_terms) AS k WHERE k <> 'showroom_name';
    IF v_keys IS DISTINCT FROM c_keys
       OR jsonb_typeof(p_terms -> 'end_not_stated') <> 'boolean'
       OR jsonb_typeof(p_terms -> 'rent_not_stated') <> 'boolean' THEN
        RETURN 'invalid_terms';
    END IF;
    FOREACH v_key IN ARRAY ARRAY['start_date', 'end_date', 'start_hijri', 'end_hijri'] LOOP
        IF jsonb_typeof(p_terms -> v_key) NOT IN ('string', 'null') THEN
            RETURN 'invalid_terms';
        END IF;
    END LOOP;
    IF jsonb_typeof(p_terms -> 'annual_rent') NOT IN ('number', 'null') THEN
        RETURN 'invalid_terms';
    END IF;
    IF p_terms ? 'showroom_name'
       AND (jsonb_typeof(p_terms -> 'showroom_name') NOT IN ('string', 'null')
            OR (p_terms ->> 'showroom_name' IS NOT NULL
                AND NOT authz._showroom_ok(p_terms ->> 'showroom_name'))) THEN
        RETURN 'invalid_showroom';
    END IF;
    -- The start date is always required.
    v_start := authz._iso_date(p_terms ->> 'start_date');
    IF v_start IS NULL OR extract(year FROM v_start) NOT BETWEEN 1950 AND 2100 THEN
        RETURN 'invalid_dates';
    END IF;
    IF p_terms ->> 'end_date' IS NOT NULL THEN
        v_end := authz._iso_date(p_terms ->> 'end_date');
        IF v_end IS NULL OR extract(year FROM v_end) NOT BETWEEN 1950 AND 2100
           OR v_end < v_start THEN
            RETURN 'invalid_dates';
        END IF;
    END IF;
    IF (p_terms ->> 'start_hijri' IS NOT NULL AND p_terms ->> 'start_hijri' !~ c_hijri)
       OR (p_terms ->> 'end_hijri' IS NOT NULL AND p_terms ->> 'end_hijri' !~ c_hijri) THEN
        RETURN 'invalid_dates';
    END IF;
    IF p_terms ->> 'annual_rent' IS NOT NULL THEN
        v_rent := (p_terms ->> 'annual_rent')::numeric;
        IF v_rent < 0 OR v_rent >= 1000000000000 OR v_rent <> round(v_rent, 2) THEN
            RETURN 'invalid_rent';
        END IF;
    END IF;
    -- Never a silent empty value: a value or its mark, not both and not neither.
    IF (p_terms ->> 'end_date' IS NULL) <> (p_terms -> 'end_not_stated')::boolean
       OR (p_terms ->> 'annual_rent' IS NULL) <> (p_terms -> 'rent_not_stated')::boolean THEN
        RETURN 'terms_incomplete';
    END IF;
    RETURN NULL;
END
$$;

-- authz._write_terms of 0033, which also writes the showroom name when the terms name it, and
-- audits its old, suggested and new value. The confirmation functions of 0033 call it and are
-- unchanged: a changed showroom name alone needs no reason (the reason rule of OPEN-26 is about
-- the dates and the rent).
CREATE OR REPLACE FUNCTION authz._write_terms(
    p_actor uuid, p_contract_id uuid, p_terms jsonb, p_action text, p_reason text, p_run uuid
) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_old jsonb := authz._terms_of(p_contract_id);
    v_first boolean;
    v_run uuid := p_run;
    v_names boolean := p_terms ? 'showroom_name';
    v_old_name text;
    v_suggested text;
BEGIN
    SELECT c.showroom_name INTO v_old_name FROM app.contracts c WHERE c.id = p_contract_id;
    SELECT d.showroom_suggested INTO v_suggested
    FROM app.contract_documents d WHERE d.contract_id = p_contract_id AND d.is_current;
    SELECT c.terms_confirmed_at IS NULL INTO v_first
    FROM app.contracts c WHERE c.id = p_contract_id;
    UPDATE app.contracts c
    SET effective_from = authz._iso_date(p_terms ->> 'start_date'),
        effective_to = authz._iso_date(p_terms ->> 'end_date'),
        annual_rent = (p_terms ->> 'annual_rent')::numeric,
        start_hijri = p_terms ->> 'start_hijri',
        end_hijri = p_terms ->> 'end_hijri',
        end_not_stated = (p_terms -> 'end_not_stated')::boolean,
        rent_not_stated = (p_terms -> 'rent_not_stated')::boolean,
        showroom_name = CASE WHEN v_names THEN p_terms ->> 'showroom_name'
                             ELSE c.showroom_name END,
        showroom_seen = v_suggested,
        terms_confirmed_at = now(), terms_confirmed_by = p_actor, terms_confirmed_run_id = v_run
    WHERE c.id = p_contract_id;
    -- The reason is typed by an administrator: kept in the audit detail only, never logged.
    PERFORM authz._audit(p_actor, p_action, 'ok', NULL, 'contract', p_contract_id::text,
        jsonb_build_object(
            'first_confirmation', v_first,
            'changed', v_old IS DISTINCT FROM authz._terms_of(p_contract_id),
            'old', CASE WHEN v_first THEN NULL ELSE v_old END,
            'new', authz._terms_of(p_contract_id),
            'reason', p_reason)
        -- The showroom name: old, suggested by the current document, and new. Contract data,
        -- like the terms beside it; only when the call named it.
        || CASE WHEN v_names THEN jsonb_build_object('showroom', jsonb_build_object(
                'old', v_old_name, 'suggested', v_suggested,
                'new', p_terms ->> 'showroom_name'))
           ELSE '{}'::jsonb END);
END
$$;

REVOKE ALL ON FUNCTION authz._showroom_ok(text) FROM PUBLIC;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
