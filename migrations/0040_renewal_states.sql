-- 0040 — The renewal state of a contract, for the derived status (OPEN-24,
-- docs/design/bulk-import-design.md section 5.0).
--
-- Until now a contract was "renewed" from the moment its renewal was linked, also when the
-- renewal starts months later. The status now depends on the renewal's start date. The caller may
-- not be able to read the other contract of the link, so this answers for the contracts the
-- caller CAN read and never returns the other contract, its number or a date.
--
-- Additive: one function and EXECUTE on it. No table, no column, no grant on a table: the definer
-- role already reads app.contracts (0006). authz.is_renewed and authz.renewed_contracts stay
-- until a later migration; the application no longer calls them.

GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

-- One row for each contract the caller can read whose link says something about its status today:
--   renewal, for the OLD contract of a confirmed link (NULL: no confirmed renewal):
--     'taken_over'     the renewal has started
--     'starts_later'   the renewal's confirmed start is after today
--     'start_unknown'  no person has confirmed when the renewal starts
--   predecessor_running, for the NEW contract of a confirmed link: the confirmed term of the
--     contract it renews has not ended.
-- A link counts when the new contract's number is confirmed and it is not archived. Dates count
-- only when the terms of that contract are confirmed: a date read by OCR never changes the
-- status of another contract. The day is the day in Riyadh. The access rule is the one of
-- authz.renewed_contracts (0037): the caller's permissions are read once and not once a row.
CREATE FUNCTION authz.renewal_states()
    RETURNS TABLE (contract_id uuid, renewal text, predecessor_running boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    WITH me AS MATERIALIZED (
        SELECT a.id,
               authz._holds(a.id, 'contract:read_all') AS read_all,
               authz._holds(a.id, 'contract:archive') AS archive,
               authz._holds(a.id, 'contract:assign_city') AS assign_city,
               (now() AT TIME ZONE 'Asia/Riyadh')::date AS today
        FROM (SELECT authz._actor() AS id) a
        WHERE a.id IS NOT NULL
    ), links AS (
        SELECT n.id AS new_id, o.id AS old_id,
               CASE WHEN n.terms_confirmed_at IS NOT NULL THEN n.effective_from END AS new_start,
               CASE WHEN o.terms_confirmed_at IS NOT NULL AND NOT o.archived
                    THEN o.effective_to END AS old_end
        FROM app.contracts n
        JOIN app.contracts o ON o.id = n.renews_contract_id
        WHERE n.renews_contract_id IS NOT NULL
          AND n.number_confirmed_at IS NOT NULL AND NOT n.archived
    ), sides AS (
        SELECT l.old_id AS id,
               CASE WHEN l.new_start IS NULL THEN 'start_unknown'
                    WHEN l.new_start <= me.today THEN 'taken_over'
                    ELSE 'starts_later' END AS renewal,
               false AS running
        FROM links l CROSS JOIN me
        UNION ALL
        SELECT l.new_id, NULL, true
        FROM links l CROSS JOIN me
        WHERE l.old_end >= me.today
    )
    -- A contract is the old one of at most one link (0027) and the new one of at most one, so
    -- max() picks the only value there is.
    SELECT c.id, max(s.renewal), bool_or(s.running)
    FROM me
    JOIN sides s ON true
    JOIN app.contracts c ON c.id = s.id
    WHERE me.read_all
       OR (c.archived AND me.archive)
       OR (NOT c.archived
           AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = me.id)
                OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid
                    AND me.assign_city)))
    GROUP BY c.id
$$;

REVOKE ALL ON FUNCTION authz.renewal_states() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION authz.renewal_states() TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
