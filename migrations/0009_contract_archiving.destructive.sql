-- 0009 — archiving (OPEN-5, finding F-53) and service principals.
-- Design: docs/design/phase3b-plan.md sections 4.1 and 7. Destructive only by name: it replaces
-- the status check constraint; no data is deleted.

-- Archiving is a flag beside the lifecycle status, so an unarchived contract keeps its status.
-- The flag travels to every derived row through the foreign key on (id, city_id, archived),
-- exactly like the city: RLS on a derived row compares its own columns.
ALTER TABLE app.contracts
    ADD COLUMN archived    boolean     NOT NULL DEFAULT false,
    ADD COLUMN archived_at timestamptz,
    ADD COLUMN archived_by uuid        REFERENCES app.users (id) ON DELETE RESTRICT;
ALTER TABLE app.contracts
    ADD CONSTRAINT contracts_archive_consistent
        CHECK (archived = (archived_at IS NOT NULL) AND (archived_at IS NULL) = (archived_by IS NULL));
ALTER TABLE app.contracts DROP CONSTRAINT contracts_status_check;
ALTER TABLE app.contracts
    ADD CONSTRAINT contracts_status_check CHECK (status IN ('active', 'expired', 'renewed'));
-- Target of the derived tables' foreign keys (0010, 0011). Contains the RLS column "archived".
ALTER TABLE app.contracts
    ADD CONSTRAINT contracts_id_city_archived_key UNIQUE (id, city_id, archived);
-- Foreign key. Few rows are archived.
CREATE INDEX contracts_archived_by_idx ON app.contracts (archived_by) WHERE archived_by IS NOT NULL;

-- A contract that has a city never returns to the reserved UNASSIGNED city, whatever the role
-- (the owner included). This replaces the WITH CHECK of the policy contracts_authz_update,
-- which would also refuse archiving a contract that is still unassigned (0014).
CREATE FUNCTION app.contracts_never_back_to_unassigned() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.city_id <> '00000000-0000-0000-0000-000000000001'::uuid
       AND NEW.city_id = '00000000-0000-0000-0000-000000000001'::uuid THEN
        RAISE EXCEPTION 'a contract cannot return to the reserved city' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION app.contracts_never_back_to_unassigned() FROM PUBLIC;
CREATE TRIGGER contracts_never_back_to_unassigned
    BEFORE UPDATE OF city_id ON app.contracts
    FOR EACH ROW EXECUTE FUNCTION app.contracts_never_back_to_unassigned();

-- A non-person user (the folder-sync service principal, ADR-0007). It cannot log in, get a
-- session, act in an authz function, or receive a role or city through the authz functions.
ALTER TABLE app.users ADD COLUMN is_service boolean NOT NULL DEFAULT false;
