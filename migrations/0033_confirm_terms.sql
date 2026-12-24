-- P-21 (F-139, OPEN-26): the administrator confirms or corrects a contract's terms: start date,
-- end date, annual rent, and the Hijri dates when the document has them.
--
-- Until now the dates and the rent that the application shows were the extracted ones, checked
-- by no person. This migration adds the confirmed values to the contract row and the functions
-- that write them. Additive: columns, one permission, functions; nothing is dropped.
--
-- Decisions (OPEN-26, project lead, 2026-12-23):
--   1. Only administrators correct the terms of a confirmed contract; a reason is required when a
--      confirmed value changes; old and new values are audited.
--   2. No end date or no rent only with the explicit mark "not stated in the contract".
--   3. Contracts confirmed earlier are confirmed one by one: no function takes a list.
--   4. A reprocessing that reads a different value keeps the confirmed value. The row records
--      the extraction run the terms were confirmed against (terms_confirmed_run_id); the review
--      state is derived at read time from a newer run with different values, so the loader gets
--      no new privilege.
--      A confirmation names the state the administrator saw (a version token over the current
--      run and the last confirmation, from authz.terms_version); it is compared under the row
--      lock and a stale one is refused, so values of a run nobody saw are never recorded as
--      reviewed, and two administrators do not overwrite each other.
--   5. The Hijri start and end date are confirmed too, when present.
--   6. Only administrators do the first confirmation: authz.confirm_contract now also requires
--      contract:confirm_terms.

-- ================================================================ columns
ALTER TABLE app.contracts
    ADD COLUMN annual_rent numeric(14, 2),
    ADD COLUMN start_hijri text,
    ADD COLUMN end_hijri text,
    ADD COLUMN end_not_stated boolean NOT NULL DEFAULT false,
    ADD COLUMN rent_not_stated boolean NOT NULL DEFAULT false,
    ADD COLUMN terms_confirmed_at timestamptz,
    ADD COLUMN terms_confirmed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
    ADD COLUMN terms_confirmed_run_id uuid,
    ADD CONSTRAINT contracts_annual_rent_not_negative CHECK (annual_rent >= 0),
    ADD CONSTRAINT contracts_hijri_dates_format CHECK (
        (start_hijri IS NULL OR start_hijri ~ '^1[3-5][0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|30)$')
        AND (end_hijri IS NULL OR end_hijri ~ '^1[3-5][0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|30)$')),
    -- A value marked "not stated" has no value.
    ADD CONSTRAINT contracts_not_stated_has_no_value CHECK (
        (NOT end_not_stated OR effective_to IS NULL)
        AND (NOT rent_not_stated OR annual_rent IS NULL)),
    ADD CONSTRAINT contracts_terms_confirmer_complete CHECK (
        (terms_confirmed_at IS NULL) = (terms_confirmed_by IS NULL)),
    -- Confirmed terms are never silently empty (decision 2): a start date, and for the end date
    -- and the rent either a value or the mark.
    ADD CONSTRAINT contracts_confirmed_terms_complete CHECK (
        terms_confirmed_at IS NULL
        OR (effective_from IS NOT NULL
            AND (effective_to IS NOT NULL) <> end_not_stated
            AND (annual_rent IS NOT NULL) <> rent_not_stated));

-- Rule 13: the foreign key, and the queue of contracts whose terms are not confirmed.
CREATE INDEX contracts_terms_confirmed_by_idx ON app.contracts (terms_confirmed_by)
    WHERE terms_confirmed_by IS NOT NULL;
CREATE INDEX contracts_terms_unconfirmed_idx ON app.contracts (number_confirmed_at, id)
    WHERE terms_confirmed_at IS NULL AND number_confirmed_at IS NOT NULL AND NOT archived;

-- ================================================================ permission
SET LOCAL ROLE lease_db_owner;
ALTER TABLE app.permissions      NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions NO FORCE ROW LEVEL SECURITY;

INSERT INTO app.permissions (code, description) VALUES
    ('contract:confirm_terms',
     'Confirm or correct a contract''s dates and annual rent (administrators only)');

INSERT INTO app.role_permissions (role_id, permission_id)
SELECT '00000000-0000-0000-0001-000000000001'::uuid, p.id
FROM app.permissions p WHERE p.code = 'contract:confirm_terms';

ALTER TABLE app.permissions      FORCE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions FORCE ROW LEVEL SECURITY;

-- ================================================================ privileges of the definer
-- Only the confirmation functions write the terms. lease_app gets no new write.
GRANT UPDATE (effective_from, effective_to, annual_rent, start_hijri, end_hijri, end_not_stated,
              rent_not_stated, terms_confirmed_at, terms_confirmed_by, terms_confirmed_run_id)
    ON app.contracts TO lease_authz_definer;

-- ================================================================ functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- A calendar date from ISO text, or NULL when the text is not one (2025-02-30 included).
CREATE FUNCTION authz._iso_date(p_text text) RETURNS date
    LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_text IS NULL OR p_text !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' THEN
        RETURN NULL;
    END IF;
    RETURN p_text::date;
EXCEPTION WHEN others THEN
    RETURN NULL;
END
$$;

-- The reason code that refuses a terms object, or NULL when it is acceptable.
-- p_terms: exactly the keys start_date, end_date, annual_rent, start_hijri, end_hijri,
-- end_not_stated, rent_not_stated. Dates are ISO text; a missing value is JSON null.
CREATE FUNCTION authz._terms_problem(p_terms jsonb) RETURNS text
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
    SELECT array_agg(k ORDER BY k) INTO v_keys FROM jsonb_object_keys(p_terms) AS k;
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

-- The terms of a contract row as the same object (for the audit row and for comparing).
CREATE FUNCTION authz._terms_of(p_contract_id uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT jsonb_build_object(
        'start_date', c.effective_from, 'end_date', c.effective_to,
        'annual_rent', c.annual_rent, 'start_hijri', c.start_hijri, 'end_hijri', c.end_hijri,
        'end_not_stated', c.end_not_stated, 'rent_not_stated', c.rent_not_stated)
    FROM app.contracts c WHERE c.id = p_contract_id
$$;

-- The version token of a contract's terms: opaque, and different whenever the current
-- extraction run or the last confirmation is another one.
CREATE FUNCTION authz._terms_version(p_contract_id uuid, p_run uuid, p_confirmed_at timestamptz)
    RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT substr(encode(sha256(convert_to(
        p_contract_id::text || '|' || coalesce(p_run::text, '-') || '|'
        || coalesce((extract(epoch FROM p_confirmed_at) * 1000000)::bigint::text, '-'),
        'UTF8')), 'hex'), 1, 32)
$$;

-- The token for what the caller is shown now (GET terms). NULL for a contract the caller cannot
-- read, as for a missing one.
CREATE FUNCTION authz.terms_version(p_contract_id uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT authz._terms_version(
        c.id,
        (SELECT d.current_run_id FROM app.contract_documents d
         WHERE d.contract_id = c.id AND d.is_current),
        c.terms_confirmed_at)
    FROM app.contracts c
    WHERE c.id = p_contract_id AND authz._can_read_contract(authz._actor(), c.id)
$$;

-- Writes acceptable terms to a locked contract row and audits old and new values. Internal:
-- the callers have checked the permission, the contract, the terms and the version token.
-- p_run is the extraction run the token was checked against: the run the administrator saw.
-- It is read once by the caller, so a reprocessing that ends after that read leaves a current
-- run that differs from the one recorded here, and its values ask for review.
CREATE FUNCTION authz._write_terms(
    p_actor uuid, p_contract_id uuid, p_terms jsonb, p_action text, p_reason text, p_run uuid
) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_old jsonb := authz._terms_of(p_contract_id);
    v_first boolean;
    v_run uuid := p_run;
BEGIN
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
        terms_confirmed_at = now(), terms_confirmed_by = p_actor, terms_confirmed_run_id = v_run
    WHERE c.id = p_contract_id;
    -- The reason is typed by an administrator: kept in the audit detail only, never logged.
    PERFORM authz._audit(p_actor, p_action, 'ok', NULL, 'contract', p_contract_id::text,
        jsonb_build_object(
            'first_confirmation', v_first,
            'changed', v_old IS DISTINCT FROM authz._terms_of(p_contract_id),
            'old', CASE WHEN v_first THEN NULL ELSE v_old END,
            'new', authz._terms_of(p_contract_id),
            'reason', p_reason));
END
$$;

-- The terms of a contract whose city and number are confirmed: the first confirmation of its
-- terms (contracts confirmed before this migration, one per call), a correction, or the decision
-- on a contract that a reprocessing put up for review (the new run becomes the confirmed one).
CREATE FUNCTION authz.confirm_contract_terms(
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

-- City, number, an optional renewal link, and the terms of a waiting contract: all or nothing.
-- The permission and the terms are checked before anything is written, so after the
-- confirmation (authz.confirm_contract or authz.confirm_renewal, which audit themselves) the
-- terms are written without a further refusal.
CREATE FUNCTION authz.confirm_contract_with_terms(
    p_contract_id uuid, p_city_id uuid, p_contract_number text, p_renews_contract_id uuid,
    p_terms jsonb, p_version text
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.terms_confirm';
    c_unassigned CONSTANT uuid := '00000000-0000-0000-0000-000000000001';
    v_problem text;
    v_result text;
    v_city uuid;
    v_confirmed_at timestamptz;
    v_run uuid;
    v_denied text := authz._authorize(c_action, 'contract:confirm_terms', 'contract', p_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_problem := authz._terms_problem(p_terms);
    IF v_problem IS NOT NULL THEN
        RETURN authz._reject(c_action, v_problem, 'contract', p_contract_id::text);
    END IF;
    -- With a renewal link: the links' advisory lock before the row lock, the order of
    -- authz.confirm_renewal (0027), so that the two paths cannot wait for each other.
    IF p_renews_contract_id IS NOT NULL THEN
        PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('contract.link_renewal'));
    END IF;
    -- The readings the administrator saw must be those of the current run. Only for a contract
    -- that waits: any other one gets the answer of the confirmation below, whatever the token.
    SELECT c.city_id, c.terms_confirmed_at INTO v_city, v_confirmed_at
    FROM app.contracts c WHERE c.id = p_contract_id FOR UPDATE;
    SELECT d.current_run_id INTO v_run
    FROM app.contract_documents d WHERE d.contract_id = p_contract_id AND d.is_current;
    IF v_city = c_unassigned AND p_version IS DISTINCT FROM
       authz._terms_version(p_contract_id, v_run, v_confirmed_at) THEN
        RETURN authz._reject(c_action, 'stale', 'contract', p_contract_id::text);
    END IF;
    IF p_renews_contract_id IS NULL THEN
        v_result := authz.confirm_contract(p_contract_id, p_city_id, p_contract_number);
    ELSE
        v_result := authz.confirm_renewal(
            p_contract_id, p_city_id, p_contract_number, p_renews_contract_id);
    END IF;
    IF v_result <> 'ok' THEN
        RETURN v_result;
    END IF;
    PERFORM authz._write_terms(authz._actor(), p_contract_id, p_terms, c_action, NULL, v_run);
    RETURN 'ok';
END
$$;

-- authz.confirm_contract (0024) with one change (decision 6): the first confirmation is for
-- administrators only, so it also requires contract:confirm_terms. Everything else is as 0024.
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

-- ------------------------------------------------------------------ privileges
REVOKE ALL ON FUNCTION
    authz._iso_date(text),
    authz._terms_problem(jsonb),
    authz._terms_of(uuid),
    authz._terms_version(uuid, uuid, timestamptz),
    authz.terms_version(uuid),
    authz._write_terms(uuid, uuid, jsonb, text, text, uuid),
    authz.confirm_contract_terms(uuid, jsonb, text, text),
    authz.confirm_contract_with_terms(uuid, uuid, text, uuid, jsonb, text)
FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
    authz.terms_version(uuid),
    authz.confirm_contract_terms(uuid, jsonb, text, text),
    authz.confirm_contract_with_terms(uuid, uuid, text, uuid, jsonb, text)
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
