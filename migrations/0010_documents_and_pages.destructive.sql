-- 0010 — document versions; pages and city suggestions on the archive-aware foreign key.
-- Design: docs/design/phase3b-plan.md sections 4.1, 4.2, 4.3. Destructive only by name: it
-- replaces two foreign keys, one unique constraint, and two indexes; no data is deleted.
--
-- Every contract-derived table carries (contract_id, city_id, archived) with the foreign key
-- to contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT: moving, assigning,
-- archiving, or unarchiving a contract updates its derived rows in the same transaction, and a
-- contract with derived rows cannot be deleted (OPEN-5: no deletion).
--
-- Precondition: contract_pages is empty (the new column document_id is NOT NULL). A development
-- database created before P-13 is recreated (README, "Upgrading from Phase 3a").

-- One row per document version (ADR-0006, ADR-0007). Provenance as reported by the source.
CREATE TABLE app.contract_documents (
    id                 uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id        uuid        NOT NULL,
    city_id            uuid        NOT NULL,
    archived           boolean     NOT NULL DEFAULT false,
    version            integer     NOT NULL CHECK (version > 0),
    source_item_id     text        NOT NULL CHECK (char_length(source_item_id) BETWEEN 1 AND 256),
    source_etag        text        NOT NULL CHECK (char_length(source_etag) BETWEEN 1 AND 256),
    source_path        text        NOT NULL CHECK (char_length(source_path) BETWEEN 1 AND 1024),
    source_modified_at timestamptz NOT NULL,
    -- As reported by the source; may name a person. Confidential, RLS-protected, never logged.
    source_modified_by text        NOT NULL CHECK (char_length(source_modified_by) BETWEEN 1 AND 320),
    content_sha256     bytea       NOT NULL CHECK (octet_length(content_sha256) = 32),
    page_count         integer     CHECK (page_count > 0),
    created_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contract_documents_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    -- The latest version of a contract; also a lookup by contract_id.
    CONSTRAINT contract_documents_contract_version_key UNIQUE (contract_id, version),
    -- A known content is never stored twice (ADR-0007, T30).
    CONSTRAINT contract_documents_content_sha256_key UNIQUE (content_sha256),
    -- Targets of the derived rows' and the jobs' document foreign keys: the document they point
    -- to belongs to the same contract (and, for a job, has the same content).
    CONSTRAINT contract_documents_id_contract_key UNIQUE (id, contract_id),
    CONSTRAINT contract_documents_job_target_key UNIQUE (id, contract_id, content_sha256)
);
-- Foreign key (the cascade of a move or an archive); contains the RLS column "archived".
CREATE INDEX contract_documents_contract_fkey_idx
    ON app.contract_documents (contract_id, city_id, archived);
-- RLS predicate column.
CREATE INDEX contract_documents_city_id_idx ON app.contract_documents (city_id);
-- Synchronization lookup by the source's item id (Phase 4).
CREATE INDEX contract_documents_source_item_id_idx ON app.contract_documents (source_item_id);
ALTER TABLE app.contract_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.contract_documents FORCE ROW LEVEL SECURITY;

-- Pages belong to a document version; old versions are kept, so the page number is unique per
-- version, not per contract.
ALTER TABLE app.contract_pages
    ADD COLUMN archived    boolean NOT NULL DEFAULT false,
    ADD COLUMN document_id uuid    NOT NULL;
ALTER TABLE app.contract_pages DROP CONSTRAINT contract_pages_contract_fkey;
ALTER TABLE app.contract_pages
    ADD CONSTRAINT contract_pages_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    ADD CONSTRAINT contract_pages_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT;
ALTER TABLE app.contract_pages DROP CONSTRAINT contract_pages_contract_page_key;
-- Pages of a version in order; also the document foreign key (leading column).
ALTER TABLE app.contract_pages
    ADD CONSTRAINT contract_pages_document_page_key UNIQUE (document_id, page_number);
DROP INDEX app.contract_pages_contract_city_idx;
CREATE INDEX contract_pages_contract_fkey_idx ON app.contract_pages (contract_id, city_id, archived);

ALTER TABLE app.city_suggestions ADD COLUMN archived boolean NOT NULL DEFAULT false;
ALTER TABLE app.city_suggestions DROP CONSTRAINT city_suggestions_contract_fkey;
ALTER TABLE app.city_suggestions
    ADD CONSTRAINT city_suggestions_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT;
DROP INDEX app.city_suggestions_contract_city_idx;
-- Foreign key; the latest suggestion of a contract (authz.assign_contract_city).
CREATE INDEX city_suggestions_contract_fkey_idx
    ON app.city_suggestions (contract_id, city_id, archived);
