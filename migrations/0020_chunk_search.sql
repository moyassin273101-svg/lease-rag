-- 0020 — Arabic keyword search over chunks (Phase 5a; docs/design/phase4-plan.md section 13).
--
-- search_text: the chunk's search terms, written by whoever writes the chunk (the loader, the
--   development seed) with lease_rag.search.text.index_text: letters folded, diacritics removed,
--   digits in Western form, lower case, one term per word plus the word without its article.
--   Normalization lives in ONE place (Python) and is applied to the query in the same way.
-- search_tsv: generated from search_text with the 'simple' configuration (PostgreSQL has no
--   Arabic stemmer; the terms are already normalized, so 'simple' only splits on spaces).
--
-- No new privilege and no new policy: lease_app_rw reads chunks through the existing table grant
-- and the existing ARCHIVE_AWARE_SELECT policy, so search returns only rows the user may read
-- (CLAUDE.md rules 7 and 8). lease_ingest_rw writes the new column through its existing table
-- INSERT grant and job-scoped policy. Rows that exist already keep an empty search_text and are
-- found again after re-processing (development data: the seed fills it).

ALTER TABLE app.contract_chunks
    ADD COLUMN search_text text NOT NULL DEFAULT ''
        CONSTRAINT contract_chunks_search_text_length CHECK (char_length(search_text) <= 60000),
    ADD COLUMN search_tsv tsvector
        GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, search_text)) STORED;

-- Asked for by P-14 (item 6). Measured on the development database: the planner does NOT use
-- this index for lease_app. The match operator (ts_match_vq) is not leakproof, so under row
-- level security it is evaluated only after the policy's own conditions and cannot be an index
-- condition; the query reads the caller's visible chunks and filters them. Finding F-93 and
-- docs/design/phase4-plan.md section 13 hold the plan and the options. The index is kept as
-- the prompt asked, until that decision.
CREATE INDEX contract_chunks_search_tsv_idx ON app.contract_chunks USING gin (search_tsv);
