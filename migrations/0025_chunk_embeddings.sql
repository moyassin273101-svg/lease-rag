-- 0025 — Embeddings of chunks (Phase 6, P-16; docs/design/phase6-plan.md section 4, ADR-0013).
--
-- One row per chunk and model. Embeddings are as sensitive as the chunk text (CLAUDE.md rule 8):
-- the same lineage (contract, city, archived, document, run), the same read policy for the
-- runtime role, the same job-scoped insert policy for the loader, and they go when the chunk
-- goes (ON DELETE CASCADE). A city move or an archiving reaches them through the same composite
-- foreign key to contracts (ON UPDATE CASCADE) as for chunks. A separate table, not a column:
-- chunks are insert-only for every role, and a backfill or a model change must not need UPDATE
-- on them. Only rows of a contract's current version and run are searched (the join on
-- contract_documents.is_current and current_run_id, as for chunks), so rows of other versions
-- are retired from search without being changed.
--
-- vector(384): intfloat/multilingual-e5-small (ADR-0013). Distances are cosine (normalized vectors).

CREATE TABLE app.chunk_embeddings (
    chunk_id          uuid        PRIMARY KEY,
    contract_id       uuid        NOT NULL,
    city_id           uuid        NOT NULL,
    archived          boolean     NOT NULL DEFAULT false,
    document_id       uuid        NOT NULL,
    extraction_run_id uuid        NOT NULL,
    model             text        NOT NULL CHECK (char_length(model) BETWEEN 1 AND 200),
    embedding         ext.vector(384) NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chunk_embeddings_chunk_fkey FOREIGN KEY (chunk_id)
        REFERENCES app.contract_chunks (id) ON DELETE CASCADE,
    CONSTRAINT chunk_embeddings_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT chunk_embeddings_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT,
    CONSTRAINT chunk_embeddings_run_fkey FOREIGN KEY (extraction_run_id, contract_id)
        REFERENCES app.extraction_runs (id, contract_id) ON DELETE RESTRICT
);

-- Every foreign key and every column of the policies (CLAUDE.md rule 13).
CREATE INDEX chunk_embeddings_contract_fkey_idx
    ON app.chunk_embeddings (contract_id, city_id, archived);
CREATE INDEX chunk_embeddings_city_id_idx ON app.chunk_embeddings (city_id);
CREATE INDEX chunk_embeddings_document_id_idx ON app.chunk_embeddings (document_id);
CREATE INDEX chunk_embeddings_run_idx ON app.chunk_embeddings (extraction_run_id, contract_id);
-- Nearest neighbours by cosine distance. Under row level security the policy filters the rows
-- the index returns; search sets hnsw.iterative_scan transaction-locally so that enough visible
-- rows come back (pgvector 0.8+; the image has 1.0).
CREATE INDEX chunk_embeddings_embedding_idx
    ON app.chunk_embeddings USING hnsw (embedding ext.vector_cosine_ops);

ALTER TABLE app.chunk_embeddings ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chunk_embeddings FORCE ROW LEVEL SECURITY;

-- The vector type and its operators live in schema ext (initdb). USAGE lets the two roles name
-- them; the schema holds no table, so this opens no data.
GRANT USAGE ON SCHEMA ext TO lease_app_rw, lease_ingest_rw;

GRANT SELECT ON app.chunk_embeddings TO lease_app_rw;
GRANT SELECT, INSERT ON app.chunk_embeddings TO lease_ingest_rw;

-- The text of contract_chunks_app_select (migration 0014), on this table.
CREATE POLICY chunk_embeddings_app_select ON app.chunk_embeddings
    FOR SELECT TO lease_app_rw
    USING ((NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active)
              OR (city_id = '00000000-0000-0000-0000-000000000001'::uuid AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:assign_city'))))
        OR EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:read_all')
        OR (archived AND EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:archive')));

-- The texts of contract_chunks_loader_select and _insert (migration 0014): only while the
-- loader holds a running job for the contract.
CREATE POLICY chunk_embeddings_loader_select ON app.chunk_embeddings
    FOR SELECT TO lease_ingest_rw
    USING (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = chunk_embeddings.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
CREATE POLICY chunk_embeddings_loader_insert ON app.chunk_embeddings
    FOR INSERT TO lease_ingest_rw
    WITH CHECK (EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = NULLIF(current_setting('app.user_id', true), '')::uuid AND u.is_active AND p.code = 'contract:ingest')
        AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = chunk_embeddings.contract_id AND j.status = 'running' AND j.lease_expires_at > now()));
