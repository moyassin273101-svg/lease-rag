-- 0001 — bookkeeping of applied migrations.
-- Written and read only by the migration runner, acting as lease_db_owner. No other role has
-- any privilege here. The owner is subject to RLS too (FORCE), so it gets explicit policies.
CREATE TABLE migrate.schema_migrations (
    version    integer     PRIMARY KEY CHECK (version > 0),
    name       text        NOT NULL,
    checksum   text        NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),
    applied_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE migrate.schema_migrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE migrate.schema_migrations FORCE ROW LEVEL SECURITY;

CREATE POLICY schema_migrations_owner_select ON migrate.schema_migrations
    FOR SELECT TO lease_db_owner
    USING (pg_has_role(session_user, 'lease_db_owner', 'MEMBER'));
CREATE POLICY schema_migrations_owner_insert ON migrate.schema_migrations
    FOR INSERT TO lease_db_owner
    WITH CHECK (pg_has_role(session_user, 'lease_db_owner', 'MEMBER'));
