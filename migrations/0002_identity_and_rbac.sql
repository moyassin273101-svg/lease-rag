-- 0002 — users and RBAC tables.
-- Every table is created with RLS enabled and forced; grants and policies follow in 0006, so
-- until then nobody but a migration can read or write these tables.
-- Design: docs/design/phase3a-plan.md sections 6 and 7.

CREATE TABLE app.users (
    id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    -- The identity provider's subject. Development login uses "dev:<name>".
    external_subject text        NOT NULL CHECK (char_length(external_subject) BETWEEN 1 AND 255),
    email            text        NOT NULL CHECK (char_length(email) BETWEEN 3 AND 320),
    display_name     text        NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 200),
    is_active        boolean     NOT NULL DEFAULT true,
    created_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT users_external_subject_key UNIQUE (external_subject)
);
-- Login lookup and integrity: one account per address, whatever the letter case.
CREATE UNIQUE INDEX users_email_lower_key ON app.users (lower(email));
ALTER TABLE app.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.users FORCE ROW LEVEL SECURITY;

CREATE TABLE app.roles (
    id          uuid    PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text    NOT NULL CHECK (name ~ '^[a-z][a-z0-9_]{1,62}$'),
    description text    NOT NULL DEFAULT '' CHECK (char_length(description) <= 500),
    is_system   boolean NOT NULL DEFAULT false,
    CONSTRAINT roles_name_key UNIQUE (name)
);
ALTER TABLE app.roles ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.roles FORCE ROW LEVEL SECURITY;

CREATE TABLE app.permissions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code        text NOT NULL CHECK (code ~ '^[a-z_]+:[a-z_]+$'),
    description text NOT NULL CHECK (char_length(description) BETWEEN 1 AND 500),
    CONSTRAINT permissions_code_key UNIQUE (code)
);
-- The permission catalogue. It equals lease_rag.domain.permissions (a test compares the two):
-- every code here is one the code checks. Inserted before FORCE is set, by the owner.
INSERT INTO app.permissions (code, description) VALUES
    ('contract:read',        'Read contracts of the cities granted to the user'),
    ('contract:read_all',    'Read every contract, including unassigned ones (read only)'),
    ('contract:assign_city', 'Give an unassigned contract its city; see unassigned contracts'),
    ('contract:change_city', 'Move a contract from one city to another'),
    ('user:manage',          'Grant and revoke roles'),
    ('user:manage_cities',   'Grant and revoke cities for users'),
    ('city:manage',          'Add cities and spelling variants to the city list');
ALTER TABLE app.permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.permissions FORCE ROW LEVEL SECURITY;

CREATE TABLE app.role_permissions (
    role_id       uuid NOT NULL REFERENCES app.roles (id) ON DELETE CASCADE,
    permission_id uuid NOT NULL REFERENCES app.permissions (id) ON DELETE CASCADE,
    PRIMARY KEY (role_id, permission_id)
);
-- Foreign key; "which roles carry this permission".
CREATE INDEX role_permissions_permission_id_idx ON app.role_permissions (permission_id);
ALTER TABLE app.role_permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.role_permissions FORCE ROW LEVEL SECURITY;

CREATE TABLE app.user_roles (
    user_id    uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    role_id    uuid        NOT NULL REFERENCES app.roles (id) ON DELETE CASCADE,
    granted_by uuid        REFERENCES app.users (id) ON DELETE RESTRICT,
    granted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, role_id)
);
-- Foreign keys. The primary key (user_id, role_id) serves the per-request permission lookup
-- and the contract:read_all branch of the RLS predicate.
CREATE INDEX user_roles_role_id_idx ON app.user_roles (role_id);
CREATE INDEX user_roles_granted_by_idx ON app.user_roles (granted_by);
ALTER TABLE app.user_roles ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.user_roles FORCE ROW LEVEL SECURITY;
