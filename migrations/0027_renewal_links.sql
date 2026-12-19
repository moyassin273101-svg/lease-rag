-- P-16 PR-3 (item E, F-105, ADR-0006): renewal links.
--
-- authz.link_renewal(new, old) records that the confirmed contract `new` renews the confirmed
-- contract `old`. Same pattern as authz.confirm_contract (0024): SECURITY DEFINER owned by
-- lease_authz_definer, permission contract:assign_city, every answer audited.
-- authz.confirm_renewal confirms a waiting contract and links it in one step: the route
-- POST /admin/pending/{id}/confirm calls it when the body names renews_contract_id.
--
-- Rules:
--   * the caller can read both contracts (authz._can_read_contract), else `not_found`;
--   * both are not archived and have a confirmed number (OPEN-23), else `archived` or
--     `not_confirmed`;
--   * `new` renews nothing yet (`already_links`), `old` is renewed by no other contract
--     (`already_renewed`), and the link closes no chain back to `new` (`cycle`).
-- All link writes take one transaction-level advisory lock, so two links that would each pass
-- the cycle check alone cannot both commit. The unique index below holds the "one renewal per
-- old contract" rule for every role, also without the function.
-- Not destructive: one index, one column privilege, two functions.

-- One contract renews an old contract at most once. The index of 0004 (same column, same
-- predicate, not unique) is now redundant; dropping it is a destructive change (HANDOFF F-119).
CREATE UNIQUE INDEX contracts_one_renewal_idx ON app.contracts (renews_contract_id)
    WHERE renews_contract_id IS NOT NULL;

GRANT UPDATE (renews_contract_id) ON app.contracts TO lease_authz_definer;

-- ================================================================ functions
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

CREATE FUNCTION authz.link_renewal(p_new_contract_id uuid, p_old_contract_id uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_action CONSTANT text := 'contract.link_renewal';
    v_actor uuid;
    v_new record;
    v_old record;
    v_denied text := authz._authorize(c_action, 'contract:assign_city', 'contract', p_new_contract_id::text);
BEGIN
    IF v_denied IS NOT NULL THEN
        RETURN v_denied;
    END IF;
    v_actor := authz._actor();
    IF p_new_contract_id IS NULL OR p_old_contract_id IS NULL
       OR p_new_contract_id = p_old_contract_id THEN
        RETURN authz._reject(c_action, 'invalid_argument', 'contract', NULL);
    END IF;
    -- One link at a time in the whole database: the cycle check reads rows of other contracts
    -- that row locks on these two would not cover.
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext(c_action));
    -- Missing and unreadable get the same answer; nothing is locked for a caller who cannot
    -- read the contract.
    IF NOT authz._can_read_contract(v_actor, p_new_contract_id)
       OR NOT authz._can_read_contract(v_actor, p_old_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'contract', p_new_contract_id::text);
    END IF;
    -- Both rows locked, in id order, so two transactions on the same pair cannot deadlock.
    PERFORM 1 FROM app.contracts c
    WHERE c.id IN (p_new_contract_id, p_old_contract_id)
    ORDER BY c.id
    FOR UPDATE;
    -- Again under the locks: a move between the first check and the lock could have taken a
    -- contract out of the caller's reach (review of #26).
    IF NOT authz._can_read_contract(v_actor, p_new_contract_id)
       OR NOT authz._can_read_contract(v_actor, p_old_contract_id) THEN
        RETURN authz._reject(c_action, 'not_found', 'contract', p_new_contract_id::text);
    END IF;
    SELECT c.archived, c.number_confirmed_at, c.renews_contract_id INTO v_new
    FROM app.contracts c WHERE c.id = p_new_contract_id;
    SELECT c.archived, c.number_confirmed_at INTO v_old
    FROM app.contracts c WHERE c.id = p_old_contract_id;
    IF v_new.archived OR v_old.archived THEN
        RETURN authz._reject(c_action, 'archived', 'contract', p_new_contract_id::text);
    END IF;
    IF v_new.number_confirmed_at IS NULL OR v_old.number_confirmed_at IS NULL THEN
        RETURN authz._reject(c_action, 'not_confirmed', 'contract', p_new_contract_id::text);
    END IF;
    IF v_new.renews_contract_id IS NOT NULL THEN
        RETURN authz._reject(c_action, 'already_links', 'contract', p_new_contract_id::text);
    END IF;
    IF EXISTS (SELECT 1 FROM app.contracts c WHERE c.renews_contract_id = p_old_contract_id) THEN
        RETURN authz._reject(c_action, 'already_renewed', 'contract', p_new_contract_id::text);
    END IF;
    -- The chain that starts at the old contract (old, what old renews, ...) must not reach new.
    -- The chain is finite: no cycle can exist, since every link was made by this function.
    IF EXISTS (
        WITH RECURSIVE chain(id) AS (
            SELECT p_old_contract_id
            UNION
            SELECT c.renews_contract_id FROM app.contracts c JOIN chain ON c.id = chain.id
            WHERE c.renews_contract_id IS NOT NULL
        )
        SELECT 1 FROM chain WHERE chain.id = p_new_contract_id
    ) THEN
        RETURN authz._reject(c_action, 'cycle', 'contract', p_new_contract_id::text);
    END IF;
    UPDATE app.contracts c SET renews_contract_id = p_old_contract_id
    WHERE c.id = p_new_contract_id;
    PERFORM authz._audit(v_actor, c_action, 'ok', NULL, 'contract', p_new_contract_id::text,
        jsonb_build_object('renews_contract_id', p_old_contract_id));
    RETURN 'ok';
END
$$;

-- Confirm (authz.confirm_contract) and link (authz.link_renewal) in one step: both or neither.
-- When the link is refused, the confirmation is undone and the refusal is recorded again,
-- since undoing the block also undoes the audit row link_renewal wrote.
CREATE FUNCTION authz.confirm_renewal(
    p_contract_id uuid, p_city_id uuid, p_contract_number text, p_renews_contract_id uuid
) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_result text;
    v_link text;
BEGIN
    -- The links' advisory lock first, before confirm_contract locks the row: every path then
    -- takes "advisory lock, then rows", and two of them cannot wait for each other (review of
    -- #26). link_renewal takes it again; a transaction holds it once.
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('contract.link_renewal'));
    BEGIN
        v_result := authz.confirm_contract(p_contract_id, p_city_id, p_contract_number);
        IF v_result = 'ok' THEN
            v_link := authz.link_renewal(p_contract_id, p_renews_contract_id);
            IF v_link <> 'ok' THEN
                RAISE EXCEPTION USING ERRCODE = 'LR001';
            END IF;
        END IF;
    EXCEPTION WHEN SQLSTATE 'LR001' THEN
        PERFORM authz._audit(authz._actor(), 'contract.link_renewal',
            split_part(v_link, ':', 1), split_part(v_link, ':', 2), 'contract',
            p_contract_id::text, NULL);
        RETURN v_link;
    END;
    RETURN v_result;
END
$$;

-- ------------------------------------------------------------------ privileges
REVOKE ALL ON FUNCTION
    authz.link_renewal(uuid, uuid),
    authz.confirm_renewal(uuid, uuid, text, uuid)
FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
    authz.link_renewal(uuid, uuid),
    authz.confirm_renewal(uuid, uuid, text, uuid)
TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
