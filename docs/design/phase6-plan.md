# Phase 6 plan (P-16) — local embeddings, hybrid search, renewal links, concurrency harness

Status: plan, written before the implementation (P-16). Development environment only: the local
compose stack with **synthetic** contracts. Results and deviations are added per pull request at
the end.

Builds on [phase5b-plan.md](phase5b-plan.md) (current versions, measurement),
[phase4-plan.md](phase4-plan.md) (ingestion, keyword search) and
[ADR-0003](../adr/0003-hosted-models-with-conditions.md),
[ADR-0006](../adr/0006-contract-lifecycle-renewals.md),
[ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md),
[ADR-0010](../adr/0010-right-sized-scalability.md),
[ADR-0011](../adr/0011-v1-technology-stack-and-repository-layout.md).
Project lead decisions of 2026-12-17: a local open-source embedding model is approved (PyTorch
and sentence-transformers, for the embedder only); no hosted model call (OPEN-7 stays open).

## 1. What exists (inspection)

- **Search.** `repositories._SEARCH_CHUNKS`: one statement in the user's transaction under RLS.
  OR query of the normalized terms over `contract_chunks.search_tsv`, current version and run
  only, score = sum over matched terms of `ln(1 + matched / chunks with the term)`, ties by
  `ts_rank_cd`. Reads that only `contract:read_all` allowed are audited once per contract (T51).
- **Cost (F-108).** Every chunk that matches any term is ranked: about 30–50 µs per visible
  chunk; p95 up to 0.6 s (city user, 10,000 chunks) and 2.4 s (read-all, 50,000).
- **GIN index (F-93).** `contract_chunks_search_tsv_idx` is never used: `@@` is not leakproof, so
  under RLS it runs after the policy and cannot be an index condition.
- **Chunks.** `app.contract_chunks` carries `contract_id`, `city_id`, `archived`, `document_id`,
  `extraction_run_id`; FK `(contract_id, city_id, archived)` → `contracts` with `ON UPDATE
  CASCADE` (city moves and archiving follow). `lease_app_rw`: `SELECT` only, policy
  `contract_chunks_app_select`. `lease_ingest_rw`: `SELECT, INSERT` under the job-scoped policy.
  No row is updated or deleted; non-current versions stay stored and are filtered by
  `contract_documents.is_current` and `current_run_id`.
- **Ports.** `ports/llm.py`: `EmbeddingProvider` (`name`, `dimension`, `embed(texts)`) and
  `AnswerProvider`; `providers/fake.py` implements both. No vector column exists; no migration
  uses `vector` yet (the pgvector image is in place).
- **Loader.** `ingestion/loader.py`: one transaction per load writes run, pages, fields, chunks,
  sets `current_run_id` and promotes `is_current` under the contract lock (P-15). Failures go
  through `ingest.fail_job` (retry, `failed`, `dead`).
- **Compose.** Services `db`, `migrate`, `seed`, `purge`, `bootstrap`, `worker`, `loader`,
  `register`, `api`. Network `ingest-db` is `internal: true` (loader and register only reach the
  database). Images: `pgvector/pgvector:pg17@sha256:5b07…`, `python:3.12-slim@sha256:5b5f…`
  (API and ingestion images).
- **CI.** `python-quality` builds the API and ingestion images once, checks non-root, runs Trivy
  on both images; `vuln-scan` runs Trivy fs. Dependabot covers actions, docker (`/`), pip
  (`/requirements`), npm.
- **Seed.** `lease_rag.dev` seeds 10 contracts; `dev/measure_search.py` builds 1,000 contracts /
  50,000 chunks for the measurement.

## 2. Model spike (PR-1, item A)

- Candidates: `BAAI/bge-m3` (1024 dims) and `intfloat/multilingual-e5-base` (768), with
  `intfloat/multilingual-e5-small` (384) if CPU time is too high. License of each read from the
  model card and repository at the pinned revision; recorded in an ADR-0011 addendum.
- Weights fetched once from Hugging Face at a pinned commit revision, SHA-256 of every file
  recorded. The spike runs in a throwaway container with no repository mount for the weights;
  nothing of the weights is committed.
- Evaluation: the existing 48 questions plus 20 new paraphrase questions (no contract number, no
  exact clause words; F-96), on synthetic data only. Recall@1/3/5/10 for keyword, vector and
  hybrid per candidate; CPU throughput (chunks/s, batch 32) and query-embedding p50/p95.
- Choice rule (prompt): best hybrid recall with query p95 ≤ 150 ms and a full re-embed of 50,000
  chunks in ≤ 2 h on this machine (≥ 7 chunks/s). Recorded as a new ADR, number 0013.

## 3. Embedder service (PR-1, item B)

- `Dockerfile.embedder`, same pinned `python:3.12-slim` base (no new base image). Build stage
  installs CPU-only `torch` and `sentence-transformers` from hash-locked requirements
  (`requirements/embedder.txt`), downloads the model at the pinned revision and verifies each
  file's SHA-256 against a committed manifest; the build fails on any mismatch. Final stage:
  uid 10001, read-only root, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`.
- Compose: service `embedder` only on a new `internal: true` network `embed` shared with `api`
  and `loader`; no published port, no default network, so no route out (smoke test: an outbound
  connection from the container fails).
- API: `POST /embed` `{texts: [...]}`, at most 64 texts, each 1–2,000 characters, extra fields
  forbidden → `{vectors: [[...]], model, dimension}`. Header `X-Embedder-Key` compared in
  constant time with `LEASE_EMBEDDER_KEY` from the environment; never logged. Logs carry counts
  and durations only, never text.
- `providers/local_embedder.py`: `LocalEmbedder` implements `EmbeddingProvider` over HTTP
  with the standard library (`httpx` is only a development dependency, so no runtime dependency
  is added without approval). The API and loader
  never import torch; a unit test asserts that.

## 4. Storage (PR-1, item C)

- New table `app.chunk_embeddings` rather than a column on `contract_chunks`: chunks are
  insert-only for every role, and a model change or backfill must not need `UPDATE` on chunks.
  Columns: `chunk_id` (PK, FK → chunks), `contract_id`, `city_id`, `archived`, `document_id`,
  `extraction_run_id`, `model`, `embedding vector(N)` (N from the model decision). FK `(contract_id,
  city_id, archived)` → `contracts ON UPDATE CASCADE`, so city moves and archiving follow
  exactly as for chunks. Same `contract_chunks_app_select` predicate text for `lease_app_rw`,
  same job-scoped insert policy for `lease_ingest_rw`; `ENABLE` and `FORCE`. Indexes on every FK
  and RLS column, plus HNSW `vector_cosine_ops`.
- Retirement: embeddings follow the chunk's run; search joins the current version and run as
  today, so non-current embeddings are never returned. Deletion follows chunk deletion (purge).
- Under RLS the HNSW scan returns nearest rows first and the policy filters after; a city user
  sees about a tenth of the rows. pgvector's iterative scan (`hnsw.iterative_scan`, ≥ 0.8; the
  image's version is checked first) is set transaction-local so enough rows survive the filter.
- Loader: after the chunks are written and before the promotion, the loader embeds the run's
  chunks; the version becomes current only if chunks **and** embeddings are written. Embedder
  unreachable → the job fails through `ingest.fail_job` (retried), the old version stays
  current.
- Backfill: `maint`-style job (batched, idempotent: only chunks of current runs without a row;
  resumable after a stop).

## 5. Hybrid search (PR-2, item D)

- Keyword candidates by rarest terms (F-108): term frequencies over the visible current chunks,
  then only chunks containing the rarest terms are ranked, capped at `search_keyword_k`.
- Vector candidates: top `search_vector_k` by cosine distance under RLS.
- Merge with Reciprocal Rank Fusion `Σ w / (k + rank)`; `k`, weights and candidate counts in
  settings. Same request and response; read_all audit unchanged (T51). No `SECURITY DEFINER`
  search function. If the query embedding fails, search answers from keyword candidates alone
  (documented, logged as a count, never the query).
- Measured with `dev/measure_search.py` at 1,000 contracts / 50,000 chunks: p50/p95 per query
  kind, keyword vs hybrid, query embedding included. If the GIN index stays unused, its drop is
  proposed as `*.destructive.sql` for approval.
- Deterministic seed (item F): at least three processed, city-assigned synthetic contracts with
  documented phrases (`e2e/README`).

## 6. Renewal links and concurrency harness (PR-3, items E and G)

- `authz.link_renewal(new_contract_id, old_contract_id)`: definer pattern, `contract:assign_city`,
  both numbers confirmed, caller reads both, no cycle, one renewal per old contract (unique
  index), audited; refusals ok / denied / rejected as the existing functions. Confirmation body
  gains optional `renews_contract_id`: unreadable → 404, conflicts → neutral 409.
- `tests/db/concurrency.py`: two connections with barriers (advisory locks) and a helper that
  proves a second statement waited. Covers `link_renewal` twice on one old contract, confirm vs
  assign, and the promotion race.

## 7. Open points to settle while building

- The image's pgvector version (iterative scan).
- CI cost: the embedder image bakes in the model (≈ 0.5–2.3 GB by candidate); the build is cached
  per revision, otherwise every CI run downloads it.
- New dependencies, by name, only within the approval: `torch` (CPU), `sentence-transformers`
  and what they pull in, in the embedder image only.

## 8. Results (PR-1) — spike, ADR-0013, embedder, storage, loader, backfill

- **Model:** `intfloat/multilingual-e5-small` (MIT, 384 dimensions), chosen by the prompt's rule;
  full comparison table and method in [ADR-0013](../adr/0013-local-embedding-model.md). Hybrid
  recall@1 on 68 synthetic questions 0.96 (keyword only 0.56); paraphrase recall@5 1.00 (keyword
  0.95, recall@1 0.85 vs 0.30). Query p95 31 ms at 4 threads; 52 chunks/s, 50,000 chunks in
  0.27 h. bge-m3 missed both limits (p95 449 ms, 2.24 h).
- **Embedder:** `Dockerfile.embedder` (2.95 GB: PyTorch CPU, scipy and scikit-learn pulled in by
  sentence-transformers, the model). Model files fetched at build time at the pinned revision,
  nine files verified against `embedder/model.lock`. Local smoke run: healthy, 384-dimension
  vectors, wrong key 401, 65 texts 422, no route out (`https://huggingface.co` unreachable from
  inside), no text in the log, uid 10001. The CI job `embedder-image` repeats this and runs Trivy.
- **Deviation:** the lock is made with `uv pip compile` (hashes from the index metadata) instead of
  pip-compile, which downloaded every PyTorch wheel to hash it; it targets linux x86-64 and
  Python 3.12 only (README, "Changing dependencies").
- **Storage:** migration 0025 as planned, plus `GRANT USAGE ON SCHEMA ext` to `lease_app_rw` and
  `lease_ingest_rw` (the vector type and operators live in `ext`; the schema holds no table).
  Policies: three, with the chunk predicates (T3 catalog and snapshot updated).
- **Loader:** embeds before its transaction; `embedder_unavailable` is retried and the previous
  version stays current (test). The loader refuses to start without an embedding provider.
- **Backfill:** `backfill_embeddings` (batch 64, two short transactions per batch, the embedder
  call between them; resumable and idempotent, tested with a provider that stops mid-run).
- **Port change:** `EmbeddingProvider.embed_query` (E5 marks queries and passages differently).

## 9. Results (PR-2) — hybrid search, F-108, deterministic seed

- **Keyword candidates (F-108).** Under row level security the GIN index is never used (the
  text-match operator is not leakproof), and `search_tsv` is stored out of line (about 1.8 KB per
  chunk): reading it for 50,000 chunks alone took about 250 ms. Migration 0026 adds
  `contract_chunks.search_keys`, the chunk's distinct lexemes as `hashtext` integers (about
  390 bytes, stored in the row). The keyword statement makes one scan of the visible current
  chunks that builds a 16-bit mask of the query terms each chunk holds (`&&` filter on the
  integer array), computes the rarity weights per distinct mask rather than per (chunk, term)
  pair, keeps the best `search_keyword_candidates` (200), and only then reads `search_tsv` of
  those to verify the match and break ties with `ts_rank_cd`. At most 16 distinct terms of a
  query count; longer queries are answered with the first 16 (HANDOFF F-117).
- **Hybrid.** Keyword and vector candidates (HNSW, `hnsw.iterative_scan = relaxed_order`,
  `ef_search` 100, both set transaction-local) in the user's transaction under RLS, fused in
  Python by Reciprocal Rank Fusion (`k` 60, weights 1.0 / 0.7, depth 50; all in settings), then
  one details statement under RLS and the read_all audit as before (T51). No `SECURITY DEFINER`
  search function. If the query embedding fails, the search answers from keyword candidates and
  logs one line without the query.
- **Recall** (68 synthetic questions, local e5-small): hybrid is at least as good as keyword in
  every group and at every cutoff.

| Questions | n | keyword @1 | hybrid @1 | keyword @5 | hybrid @5 |
|---|---|---|---|---|---|
| all | 68 | 0.56 | 0.94 | 0.99 | 1.00 |
| lookup | 24 | 0.88 | 1.00 | 1.00 | 1.00 |
| clause | 24 | 0.46 | 0.96 | 1.00 | 1.00 |
| paraphrase | 20 | 0.30 | 0.85 | 0.95 | 1.00 |
| scanned (OCR) | 21 | 0.57 | 1.00 | 1.00 | 1.00 |

- **Latency** at 1,000 contracts / 50,010 chunks (`dev/measure_search.py`, 20 runs per query
  kind, through the API, query embedding included; one laptop, CPU embedder in a container).
  p95 range over the five query kinds, ms:

| Run | keyword, city user | keyword, read_all | hybrid, city user | hybrid, read_all |
|---|---|---|---|---|
| before (P-15, F-93) | 311–593 | 1,095–2,443 | — | — |
| GIN kept, run 1 | 136–165 | 283–316 | 263–641 | 575–815 |
| GIN kept, run 2 | 139–202 | 303–367 | 208–274 | 409–593 |
| GIN dropped, run 1 | 163–204 | 318–365 | 260–332 | 467–528 |
| GIN dropped, run 2 | 190–346 | 377–425 | 225–269 | 486–555 |

  Targets (≤ 300 ms city user, ≤ 800 ms read_all): keyword meets both in every run. Hybrid meets
  both in two of the four runs; in the others single query kinds reached 641 ms (city) and
  815 ms (read_all) while other work ran on the machine. Parts at p50 / p95 (city user):
  embedding 30 / 34 ms, keyword statement 85 / 134, vector statement 25 / 32; read_all: 28 / 33,
  207 / 234, 91 / 106. Proposal for the gap: run the query embedding concurrently with the
  keyword statement (saves about 30 ms), and measure on the target host rather than a laptop.
- **GIN index (F-93), decision rule of the Architect:** drop only if keyword p95 without the
  index is within 10% for every query kind. Alternating runs (keyword only):

| Run | city: rare, number, name, clause, common | read_all: same order |
|---|---|---|
| with 1 | 212, 162, 169, 204, 206 | 338, 342, 324, 376, 413 |
| without 1 | 156, 217, 212, 223, 201 | 386, 333, 404, 506, 645 |
| with 2 | 206, 152, 157, 192, 159 | 257, 488, 386, 404, 361 |
| without 2 | 177, 152, 172, 167, 176 | 263, 328, 333, 318, 325 |

  Averaged, city number (+17%), city name (+18%) and read_all common (+25%) are more than 10%
  slower without the index, so **the index is kept** and no destructive migration is proposed.
  The plans never use the index in any run (statement-level EXPLAIN without it is within the
  same range), and the run-to-run spread is larger than the 10% band.
- **Deterministic seed (item F):** SYN-0002, SYN-0004 and SYN-0006 carry one known phrase each
  (`frontend/e2e/README.md`); compose tool `backfill-embeddings`; E2E scenario 6 searches the
  SYN-0002 phrase and checks that SYN-0006's phrase is not found for city A.

## 10. Results (PR-3) — renewal links, confirmation field, concurrency harness

- **Migration 0027** (not destructive): `authz.link_renewal(new, old)` (`SECURITY DEFINER`, owner
  `lease_authz_definer`, permission `contract:assign_city`). The caller must read both contracts
  (`not_found` otherwise); both live and with a confirmed number (`archived`, `not_confirmed`);
  `new` renews nothing yet (`already_links`); `old` is renewed by no other contract
  (`already_renewed`); the chain from `old` must not reach `new` (`cycle`). Every answer is
  audited (`contract.link_renewal`). All links take one transaction-level advisory lock, since
  the cycle check reads rows that row locks on the two contracts would not cover; the two rows
  are locked in id order. A unique partial index on `contracts.renews_contract_id` holds "one
  renewal per old contract" for every role (the non-unique index of 0004 is now redundant,
  F-119). `authz.confirm_renewal` confirms and links in one step: if the link is refused, the
  confirmation is undone and the refusal is audited again.
- **API:** `POST /admin/pending/{id}/confirm` takes an optional `renews_contract_id`. Unreadable
  or missing target: 404; archived: 404; conflict (`not_confirmed`, `already_links`,
  `already_renewed`, `cycle`): neutral 409. Extra fields stay forbidden.
- **Harness (`tests/db/concurrency.py`):** `interleave()` runs two calls on two connections; the
  first keeps its transaction open until PostgreSQL reports the second waiting for a lock
  (`pg_stat_activity.wait_event_type = 'Lock'`), so each test checks the interleaving it claims.
  Races (`tests/db/test_concurrency.py`): two renewals of one old contract (one `ok`, one
  `already_renewed`); a cycle closed from both ends at once (one `cycle`); confirmation against
  assignment and two confirmations (one `ok`, the confirmed city holds); a confirmation with a
  renewal against a link to the same old contract, in both orders (one advisory lock first on
  every path, no deadlock); two loaders making two
  versions of one contract current together (version 2 ends current; F-110). Stable over three
  repeated runs.

