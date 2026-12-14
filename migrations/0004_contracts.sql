-- 0004 — contracts and the first contract-derived tables.
-- Every derived table carries contract_id AND city_id with a composite foreign key to
-- contracts (id, city_id) ON UPDATE CASCADE: moving a contract moves its derived rows in the
-- same transaction (database-security.md section 3). No table here holds contract text yet.
-- Design: docs/design/phase3a-plan.md sections 6 and 7.

CREATE TABLE app.contracts (
    id                 uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_number    text        NOT NULL CHECK (char_length(contract_number) BETWEEN 1 AND 64),
    -- NOT NULL: a contract without a confirmed city references the reserved UNASSIGNED city.
    city_id            uuid        NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid
                                   REFERENCES app.cities (id) ON DELETE RESTRICT,
    status             text        NOT NULL DEFAULT 'active'
                                   CHECK (status IN ('active', 'expired', 'renewed', 'archived')),
    renews_contract_id uuid        REFERENCES app.contracts (id) ON DELETE RESTRICT,
    effective_from     date,
    effective_to       date,
    created_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contracts_contract_number_key UNIQUE (contract_number),
    -- Target of the composite foreign keys of every derived table.
    CONSTRAINT contracts_id_city_id_key UNIQUE (id, city_id),
    CONSTRAINT contracts_dates_in_order CHECK (effective_to >= effective_from),
    CONSTRAINT contracts_not_own_renewal CHECK (renews_contract_id <> id)
);
-- RLS predicate column (every SELECT on contracts filters by city_id) and foreign key.
CREATE INDEX contracts_city_id_idx ON app.contracts (city_id);
-- Self-reference foreign key; following a renewal chain (ADR-0006). Most rows have none.
CREATE INDEX contracts_renews_contract_id_idx ON app.contracts (renews_contract_id)
    WHERE renews_contract_id IS NOT NULL;
ALTER TABLE app.contracts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.contracts FORCE ROW LEVEL SECURITY;

CREATE TABLE app.contract_pages (
    id             uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id    uuid         NOT NULL,
    city_id        uuid         NOT NULL,
    page_number    integer      NOT NULL CHECK (page_number > 0),
    text_source    text         NOT NULL CHECK (text_source IN ('text_layer_repaired', 'ocr')),
    ocr_confidence numeric(4,3) CHECK (ocr_confidence BETWEEN 0 AND 1),
    created_at     timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT contract_pages_contract_fkey FOREIGN KEY (contract_id, city_id)
        REFERENCES app.contracts (id, city_id) ON UPDATE CASCADE ON DELETE CASCADE,
    -- Pages of a contract in order; also the lookup by contract_id.
    CONSTRAINT contract_pages_contract_page_key UNIQUE (contract_id, page_number),
    CONSTRAINT contract_pages_confidence_only_for_ocr
        CHECK (text_source = 'ocr' OR ocr_confidence IS NULL)
);
-- Composite foreign key: the cascade of a move updates rows by exactly these two columns.
CREATE INDEX contract_pages_contract_city_idx ON app.contract_pages (contract_id, city_id);
-- RLS predicate column.
CREATE INDEX contract_pages_city_id_idx ON app.contract_pages (city_id);
ALTER TABLE app.contract_pages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.contract_pages FORCE ROW LEVEL SECURITY;

-- A suggested city for a contract: data for the administrator's queue. It is never applied by
-- itself and nothing reads it to decide access (ADR-0008).
CREATE TABLE app.city_suggestions (
    id                uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id       uuid         NOT NULL,
    city_id           uuid         NOT NULL,
    suggested_city_id uuid         NOT NULL REFERENCES app.cities (id) ON DELETE RESTRICT,
    method            text         NOT NULL CHECK (method ~ '^[a-z][a-z0-9_]{1,31}$'),
    source            text         NOT NULL CHECK (source IN ('text_layer_repaired', 'ocr')),
    confidence        numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    created_at        timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT city_suggestions_contract_fkey FOREIGN KEY (contract_id, city_id)
        REFERENCES app.contracts (id, city_id) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT city_suggestions_not_system_city
        CHECK (suggested_city_id <> '00000000-0000-0000-0000-000000000001'::uuid)
);
-- Composite foreign key (cascade of a move); the suggestions of one contract.
CREATE INDEX city_suggestions_contract_city_idx ON app.city_suggestions (contract_id, city_id);
-- RLS predicate column.
CREATE INDEX city_suggestions_city_id_idx ON app.city_suggestions (city_id);
-- Foreign key.
CREATE INDEX city_suggestions_suggested_city_id_idx ON app.city_suggestions (suggested_city_id);
ALTER TABLE app.city_suggestions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.city_suggestions FORCE ROW LEVEL SECURITY;
