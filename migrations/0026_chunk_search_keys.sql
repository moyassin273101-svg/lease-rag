-- 0026: search_keys on app.contract_chunks: the chunk's search lexemes as 32-bit hashes
-- (P-16, F-108, docs/design/phase6-plan.md section 5).
--
-- Why: under row level security the text-match operator is not leakproof, so the GIN index on
-- search_tsv is never used (F-93) and a search reads every chunk the caller may see. search_tsv
-- is stored out of line (TOAST, about 1.8 kB a chunk); reading it alone for 50,000 chunks costs
-- about 250 ms on the development laptop, before any matching or ranking. search_keys holds the
-- same lexemes as sorted, distinct int4 hashes (about 400 bytes, kept in the row), so the scan
-- that finds the rarest query terms and the candidate chunks never detoasts anything; only the
-- few best candidates read search_tsv (repositories._KEYWORD_CANDIDATES).
--
-- A hash is not a secret and not a security control: two lexemes can share a hash, and search
-- confirms every candidate against search_tsv. The column is as sensitive as search_text (it is
-- derived from it) and lives in the same row, so it has the same RLS policies, the same lineage
-- and the same deletion (CLAUDE.md rule 8). No index: the column is read by a sequential scan
-- of the visible rows, exactly like search_tsv was (an index on it could not be used under RLS
-- for the same reason as F-93).

-- The same expression as the search statement uses for the query terms. IMMUTABLE: hashtext,
-- to_tsvector with an explicit configuration and tsvector_to_array are immutable.
CREATE FUNCTION app.search_keys(p_text text) RETURNS integer[]
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
AS $$
    SELECT ARRAY(SELECT DISTINCT hashtext(l)
                 FROM unnest(tsvector_to_array(to_tsvector('simple'::regconfig, p_text))) AS l
                 ORDER BY 1)
$$;
REVOKE ALL ON FUNCTION app.search_keys(text) FROM PUBLIC;
-- A generated column is computed with the privileges of the role that writes the row: the loader.
GRANT EXECUTE ON FUNCTION app.search_keys(text) TO lease_ingest_rw;

ALTER TABLE app.contract_chunks
    ADD COLUMN search_keys integer[] GENERATED ALWAYS AS (app.search_keys(search_text)) STORED;
-- Kept in the row: compressed if that helps (it rarely does for hashes), moved out of line only
-- if the row cannot fit otherwise.
ALTER TABLE app.contract_chunks ALTER COLUMN search_keys SET STORAGE MAIN;
