-- 0013 — permissions, system roles, and the folder-sync service principal.
-- Design: docs/design/phase3b-plan.md section 5. The IDs are fixed so that the application,
-- the development seed, and the tests use the same values (lease_rag.domain.permissions).
--
-- The tables already have FORCE ROW LEVEL SECURITY and the owner has no policy. As in the
-- development seed, FORCE is lifted and set again inside this one transaction: no other session
-- ever sees a table without it, and a failure rolls everything back.

ALTER TABLE app.permissions      NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.roles            NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.users            NO FORCE ROW LEVEL SECURITY;
ALTER TABLE app.user_roles       NO FORCE ROW LEVEL SECURITY;

INSERT INTO app.permissions (code, description) VALUES
    ('contract:archive',   'Archive and unarchive contracts; see archived contracts (read only)'),
    ('contract:reprocess', 'Request a new ingestion run for a contract'),
    ('contract:ingest',    'Service principal only: job-scoped access to contract data');

-- contract:read_all is in no role but reader_all, which only the bootstrap functions grant
-- (OPEN-16). contract:ingest is in no role but ingestion_service (the service principal).
INSERT INTO app.roles (id, name, description, is_system) VALUES
    ('00000000-0000-0000-0001-000000000001', 'administrator',
     'Rent department manager: users, roles, cities, contract city assignment and archiving', true),
    ('00000000-0000-0000-0001-000000000002', 'reader_all',
     'Reads every contract; granted only through the bootstrap procedure', true),
    ('00000000-0000-0000-0001-000000000003', 'city_reader',
     'Reads the contracts of the granted cities', true),
    ('00000000-0000-0000-0001-000000000004', 'ingestion_service',
     'Folder-sync service principal: job-scoped ingestion', true);

INSERT INTO app.role_permissions (role_id, permission_id)
SELECT v.role_id, p.id
FROM (VALUES
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:read'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:assign_city'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:change_city'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:archive'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'contract:reprocess'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'user:manage'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'user:manage_cities'),
    ('00000000-0000-0000-0001-000000000001'::uuid, 'city:manage'),
    ('00000000-0000-0000-0001-000000000002'::uuid, 'contract:read'),
    ('00000000-0000-0000-0001-000000000002'::uuid, 'contract:read_all'),
    ('00000000-0000-0000-0001-000000000003'::uuid, 'contract:read'),
    ('00000000-0000-0000-0001-000000000004'::uuid, 'contract:ingest')
) AS v (role_id, code)
JOIN app.permissions p ON p.code = v.code;

-- The service principal (ADR-0007): a row in users, not a database role. It cannot log in.
INSERT INTO app.users (id, external_subject, email, display_name, is_active, is_service) VALUES
    ('00000000-0000-0000-0002-000000000001', 'service:folder-sync',
     'folder-sync@service.invalid', 'Folder sync (service)', true, true);
INSERT INTO app.user_roles (user_id, role_id) VALUES
    ('00000000-0000-0000-0002-000000000001', '00000000-0000-0000-0001-000000000004');

ALTER TABLE app.permissions      FORCE ROW LEVEL SECURITY;
ALTER TABLE app.roles            FORCE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions FORCE ROW LEVEL SECURITY;
ALTER TABLE app.users            FORCE ROW LEVEL SECURITY;
ALTER TABLE app.user_roles       FORCE ROW LEVEL SECURITY;
