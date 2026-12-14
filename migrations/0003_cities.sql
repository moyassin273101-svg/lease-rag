-- 0003 — cities, spelling variants, and city grants (ADR-0008).
-- The reserved system city has a fixed ID so that constraints and policies can name it:
--   00000000-0000-0000-0000-000000000001  = UNASSIGNED
-- Design: docs/design/phase3a-plan.md sections 6 and 7.

CREATE TABLE app.cities (
    id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    code       text        NOT NULL CHECK (code ~ '^[A-Z][A-Z0-9_]{1,31}$'),
    name       text        NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
    name_ar    text        NOT NULL CHECK (char_length(name_ar) BETWEEN 1 AND 100),
    is_system  boolean     NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT cities_code_key UNIQUE (code),
    CONSTRAINT cities_name_key UNIQUE (name),
    CONSTRAINT cities_name_ar_key UNIQUE (name_ar),
    -- Exactly the reserved row is the system city; no other row can claim to be one.
    CONSTRAINT cities_system_is_reserved_row
        CHECK (is_system = (id = '00000000-0000-0000-0000-000000000001'::uuid))
);
-- The reserved city for contracts without a confirmed city. Its Arabic name is written with
-- code-point escapes ("not specified").
INSERT INTO app.cities (id, code, name, name_ar, is_system) VALUES (
    '00000000-0000-0000-0000-000000000001', 'UNASSIGNED', 'Unassigned',
    U&'\063A\064A\0631 \0645\062D\062F\062F', true
);
ALTER TABLE app.cities ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.cities FORCE ROW LEVEL SECURITY;

CREATE TABLE app.city_variants (
    id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    city_id    uuid        NOT NULL REFERENCES app.cities (id) ON DELETE RESTRICT,
    variant    text        NOT NULL CHECK (char_length(variant) BETWEEN 1 AND 100),
    -- Normalized spelling (authz.normalize_city_name): one variant names one city.
    normalized text        NOT NULL CHECK (char_length(normalized) BETWEEN 1 AND 100),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT city_variants_normalized_key UNIQUE (normalized),
    CONSTRAINT city_variants_not_system_city
        CHECK (city_id <> '00000000-0000-0000-0000-000000000001'::uuid)
);
-- Foreign key; the variants of one city.
CREATE INDEX city_variants_city_id_idx ON app.city_variants (city_id);
ALTER TABLE app.city_variants ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.city_variants FORCE ROW LEVEL SECURITY;

CREATE TABLE app.user_cities (
    user_id    uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    city_id    uuid        NOT NULL REFERENCES app.cities (id) ON DELETE RESTRICT,
    granted_by uuid        REFERENCES app.users (id) ON DELETE RESTRICT,
    granted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, city_id),
    -- The reserved city can never be granted, whoever tries and by whatever path (test T35).
    CONSTRAINT user_cities_not_system_city
        CHECK (city_id <> '00000000-0000-0000-0000-000000000001'::uuid)
);
-- The primary key (user_id, city_id) serves branch 1 of the RLS predicate: the cities of the
-- current user, read on every access to a contract-derived row. The two below are foreign keys.
CREATE INDEX user_cities_city_id_idx ON app.user_cities (city_id);
CREATE INDEX user_cities_granted_by_idx ON app.user_cities (granted_by);
ALTER TABLE app.user_cities ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.user_cities FORCE ROW LEVEL SECURITY;
