-- 0011 — the ingestion job table (ARCH-9), extraction runs, extracted fields, chunks.
-- Design: docs/design/phase3b-plan.md sections 4.2 and 4.3. No embeddings table: the embedding
-- model is undecided (ARCH-2), chunk_embeddings comes with Phase 5.

-- Functions of the loader's job life cycle (0016) live here.
CREATE SCHEMA ingest AUTHORIZATION lease_db_owner;

-- Jobs are created only by authz.request_reprocess (0015) and, from Phase 4, by
-- ingest.enqueue_document. No group role has INSERT here; state changes go through ingest.*.
CREATE TABLE app.ingestion_jobs (
    id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id      uuid        NOT NULL,
    city_id          uuid        NOT NULL,
    archived         boolean     NOT NULL DEFAULT false,
    document_id      uuid        NOT NULL,
    content_sha256   bytea       NOT NULL CHECK (octet_length(content_sha256) = 32),
    kind             text        NOT NULL CHECK (kind IN ('sync', 'reprocess')),
    reason           text        CHECK (reason ~ '^[a-z][a-z0-9_]{1,40}$'),
    status           text        NOT NULL DEFAULT 'queued'
                                 CHECK (status IN ('queued', 'running', 'succeeded', 'failed',
                                                   'integrity_mismatch', 'dead')),
    attempts         integer     NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts     integer     NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 10),
    available_at     timestamptz NOT NULL DEFAULT now(),
    claimed_by       text        CHECK (claimed_by ~ '^[A-Za-z0-9._:-]{1,64}$'),
    lease_expires_at timestamptz,
    last_error_class text        CHECK (last_error_class ~ '^[a-z][a-z0-9_]{1,40}$'),
    -- Who asked: the service principal for sync jobs, the administrator for a re-run. A record,
    -- not the source of the loader's access.
    submitted_by     uuid        NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ingestion_jobs_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    -- The job processes exactly this version of this contract.
    CONSTRAINT ingestion_jobs_document_fkey FOREIGN KEY (document_id, contract_id, content_sha256)
        REFERENCES app.contract_documents (id, contract_id, content_sha256) ON DELETE RESTRICT,
    -- Target of the runs' foreign key: a run belongs to a job of the same contract.
    CONSTRAINT ingestion_jobs_id_contract_key UNIQUE (id, contract_id),
    CONSTRAINT ingestion_jobs_attempts_within_max CHECK (attempts <= max_attempts),
    CONSTRAINT ingestion_jobs_claim_only_while_running
        CHECK ((status = 'running') = (claimed_by IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CONSTRAINT ingestion_jobs_reason_for_reprocess CHECK (kind <> 'reprocess' OR reason IS NOT NULL)
);
-- The job-scoped RLS branch: "a running job exists for this contract", evaluated per protected
-- row the loader touches. Restricted to open jobs, so it stays small.
CREATE INDEX ingestion_jobs_open_contract_idx ON app.ingestion_jobs (contract_id)
    WHERE status IN ('queued', 'running');
-- Idempotency: at most one open job per content.
CREATE UNIQUE INDEX ingestion_jobs_open_sha256_key ON app.ingestion_jobs (content_sha256)
    WHERE status IN ('queued', 'running');
-- Claim order (FOR UPDATE SKIP LOCKED) and reclaiming jobs whose worker died.
CREATE INDEX ingestion_jobs_queue_idx ON app.ingestion_jobs (available_at, created_at)
    WHERE status = 'queued';
CREATE INDEX ingestion_jobs_lease_idx ON app.ingestion_jobs (lease_expires_at)
    WHERE status = 'running';
-- Foreign keys.
CREATE INDEX ingestion_jobs_contract_fkey_idx ON app.ingestion_jobs (contract_id, city_id, archived);
CREATE INDEX ingestion_jobs_document_id_idx ON app.ingestion_jobs (document_id);
CREATE INDEX ingestion_jobs_submitted_by_idx ON app.ingestion_jobs (submitted_by);
ALTER TABLE app.ingestion_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.ingestion_jobs FORCE ROW LEVEL SECURITY;

-- One row per processing step. No error text is stored, only a code, so nothing of a contract
-- can reach this table through an error message.
CREATE TABLE app.extraction_runs (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id uuid        NOT NULL,
    city_id     uuid        NOT NULL,
    archived    boolean     NOT NULL DEFAULT false,
    job_id      uuid        NOT NULL,
    document_id uuid        NOT NULL,
    stage       text        NOT NULL CHECK (stage ~ '^[a-z][a-z0-9_]{1,31}$'),
    status      text        NOT NULL DEFAULT 'running'
                            CHECK (status IN ('running', 'succeeded', 'failed')),
    error_class text        CHECK (error_class ~ '^[a-z][a-z0-9_]{1,40}$'),
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CONSTRAINT extraction_runs_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT extraction_runs_job_fkey FOREIGN KEY (job_id, contract_id)
        REFERENCES app.ingestion_jobs (id, contract_id) ON DELETE RESTRICT,
    CONSTRAINT extraction_runs_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT,
    -- Target of the fields' and chunks' foreign keys.
    CONSTRAINT extraction_runs_id_contract_key UNIQUE (id, contract_id),
    CONSTRAINT extraction_runs_finished_when_done CHECK ((status = 'running') = (finished_at IS NULL)),
    CONSTRAINT extraction_runs_error_only_when_failed CHECK (status = 'failed' OR error_class IS NULL),
    CONSTRAINT extraction_runs_times_in_order CHECK (finished_at >= started_at)
);
CREATE INDEX extraction_runs_contract_fkey_idx ON app.extraction_runs (contract_id, city_id, archived);
CREATE INDEX extraction_runs_job_id_idx ON app.extraction_runs (job_id);
CREATE INDEX extraction_runs_document_id_idx ON app.extraction_runs (document_id);
-- Monitoring failed extractions (database-security.md section 10).
CREATE INDEX extraction_runs_failed_idx ON app.extraction_runs (contract_id) WHERE status = 'failed';
ALTER TABLE app.extraction_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.extraction_runs FORCE ROW LEVEL SECURITY;

-- Extracted values with their lineage (ADR-0009). An OCR value is verified only by a named
-- person; the loader cannot write verified_by / verified_at (0014).
CREATE TABLE app.contract_fields (
    id                uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id       uuid         NOT NULL,
    city_id           uuid         NOT NULL,
    archived          boolean      NOT NULL DEFAULT false,
    document_id       uuid         NOT NULL,
    extraction_run_id uuid         NOT NULL,
    field_name        text         NOT NULL CHECK (field_name ~ '^[a-z][a-z0-9_]{1,62}$'),
    value_text        text         NOT NULL CHECK (char_length(value_text) BETWEEN 1 AND 2000),
    page_number       integer      NOT NULL CHECK (page_number > 0),
    char_start        integer      NOT NULL CHECK (char_start >= 0),
    char_end          integer      NOT NULL,
    confidence        numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    source            text         NOT NULL CHECK (source IN ('text_layer_repaired', 'ocr')),
    verified          boolean      NOT NULL DEFAULT false,
    verified_by       uuid         REFERENCES app.users (id) ON DELETE RESTRICT,
    verified_at       timestamptz,
    created_at        timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT contract_fields_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT contract_fields_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT,
    CONSTRAINT contract_fields_run_fkey FOREIGN KEY (extraction_run_id, contract_id)
        REFERENCES app.extraction_runs (id, contract_id) ON DELETE RESTRICT,
    CONSTRAINT contract_fields_offsets_in_order CHECK (char_end >= char_start),
    CONSTRAINT contract_fields_verifier_complete CHECK ((verified_by IS NULL) = (verified_at IS NULL)),
    CONSTRAINT contract_fields_ocr_verified_by_person
        CHECK (source <> 'ocr' OR NOT verified OR verified_by IS NOT NULL)
);
CREATE INDEX contract_fields_contract_fkey_idx ON app.contract_fields (contract_id, city_id, archived);
CREATE INDEX contract_fields_city_id_idx ON app.contract_fields (city_id);
CREATE INDEX contract_fields_document_id_idx ON app.contract_fields (document_id);
CREATE INDEX contract_fields_extraction_run_id_idx ON app.contract_fields (extraction_run_id);
CREATE INDEX contract_fields_verified_by_idx ON app.contract_fields (verified_by)
    WHERE verified_by IS NOT NULL;
ALTER TABLE app.contract_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.contract_fields FORCE ROW LEVEL SECURITY;

-- Retrieval units with their page range and offsets.
CREATE TABLE app.contract_chunks (
    id                uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id       uuid        NOT NULL,
    city_id           uuid        NOT NULL,
    archived          boolean     NOT NULL DEFAULT false,
    document_id       uuid        NOT NULL,
    extraction_run_id uuid        NOT NULL,
    chunk_index       integer     NOT NULL CHECK (chunk_index >= 0),
    text              text        NOT NULL CHECK (char_length(text) BETWEEN 1 AND 20000),
    page_from         integer     NOT NULL CHECK (page_from > 0),
    page_to           integer     NOT NULL,
    char_start        integer     NOT NULL CHECK (char_start >= 0),
    char_end          integer     NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contract_chunks_contract_fkey FOREIGN KEY (contract_id, city_id, archived)
        REFERENCES app.contracts (id, city_id, archived) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT contract_chunks_document_fkey FOREIGN KEY (document_id, contract_id)
        REFERENCES app.contract_documents (id, contract_id) ON DELETE RESTRICT,
    CONSTRAINT contract_chunks_run_fkey FOREIGN KEY (extraction_run_id, contract_id)
        REFERENCES app.extraction_runs (id, contract_id) ON DELETE RESTRICT,
    -- Chunks of a run in order; also the run foreign key (leading column).
    CONSTRAINT contract_chunks_run_index_key UNIQUE (extraction_run_id, chunk_index),
    CONSTRAINT contract_chunks_pages_in_order CHECK (page_to >= page_from),
    CONSTRAINT contract_chunks_offsets_in_order CHECK (char_end >= char_start)
);
CREATE INDEX contract_chunks_contract_fkey_idx ON app.contract_chunks (contract_id, city_id, archived);
CREATE INDEX contract_chunks_city_id_idx ON app.contract_chunks (city_id);
CREATE INDEX contract_chunks_document_id_idx ON app.contract_chunks (document_id);
ALTER TABLE app.contract_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.contract_chunks FORCE ROW LEVEL SECURITY;
