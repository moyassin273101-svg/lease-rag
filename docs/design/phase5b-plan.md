# Phase 5b plan (P-15) — current versions, registration, admin API, statuses, measurement

Status: plan, written before the implementation (P-15). Development environment only: the local
compose stack with **synthetic** contracts. Results and deviations are added per pull request at
the end.

Builds on [phase4-plan.md](phase4-plan.md) (ingestion, search) and
[phase3b-plan.md](phase3b-plan.md) (tables, job functions, `authz` functions), and on
[ADR-0006](../adr/0006-contract-lifecycle-renewals.md),
[ADR-0008](../adr/0008-city-based-access.md),
[ADR-0010](../adr/0010-right-sized-scalability.md),
[ADR-0012](../adr/0012-authentication.md).

## 1. What exists (inspection)

- `main` contains PR #16 (ingestion) and PR #17 (search): 21 migrations.
- **Versions.** `contract_documents` has one row per document version (`contract_id`, `version`,
  `source_item_id`, `content_sha256`, `page_count`). `ingest.enqueue_document` (0019) gives a new
  file of a known source item the next version number **at registration**.
- **Runs and chunks.** `extraction_runs` (one per load), `contract_chunks` and `contract_fields`
  carry `document_id` and `extraction_run_id`. `contract_pages` is per document version.
- **How search picks today.** Per contract the highest version with a page count, and of it the
  newest run that wrote chunks (`repositories._SEARCH_CHUNKS`). Nothing records which run is
  current (F-97). The contract detail counts the pages of the highest version (F-88).
- **Loader.** Success: one transaction writes the run, pages, fields, chunks, the city
  suggestion, marks the run succeeded and finishes the job. Failure: `ingest.fail_job` (queue
  again, `failed`, `integrity_mismatch`, or `dead`); `ingest.claim_job` marks a job `dead` when
  its lease expired with no attempt left.
- **Registration.** The `lease_fetch` login may only execute `ingest.enqueue_document`. The
  function takes the item ID from its argument; the development tool passes `dev:<file name>`
  (F-90).
- **Permissions.** `contract:assign_city`, `contract:change_city`, `city:manage`, `user:manage`,
  `user:manage_cities` exist (0002, 0013). `authz` has `assign_contract_city`, `move_contract`,
  `add_city`, `add_city_variant`, `grant_city`, `revoke_city`, `grant_role`, `revoke_role`,
  `request_reprocess`. There is no function that replaces a contract number, changes a city, or
  activates a user, and none that links a renewal (`authz.link_renewal` of ADR-0006 is not built).
- **Audit.** `audit_log` (actor, action, outcome, reason code, target, detail). Written by the
  `authz` and `ingest` functions and, for reads allowed only by `contract:read_all`, by the API
  in the transaction of the read.
- **Runtime role.** `lease_app_rw` reads `contract_documents`, `contract_fields` and
  `contract_chunks` under the city policy. It cannot read `extraction_runs` or `ingestion_jobs`.

## 2. Pull requests

Three pull requests, **stacked** (each on the one before; none is merged by the agent):

| PR | Branch | Content |
|---|---|---|
| PR-1 | `feat/phase5b-current-version` | A current version, B registration, G small fixes |
| PR-2 | `feat/phase5b-admin-api` | C admin API, D statuses and versions |
| PR-3 | `feat/phase5b-measurement-ci` | E measurement, F e2e job and CodeRabbit configuration |

## 3. A — current version (F-97, F-88)

**Data (migration 0022).** On `contract_documents`:

- `current_run_id` — the run whose chunks and fields count for this version. Foreign key
  `(current_run_id, id)` to `extraction_runs (id, document_id)`, so the run is one of this
  document. Indexed.
- `is_current` — this version is the contract's current one. At most one per contract (partial
  unique index on `contract_id`). A current version must have a current run (CHECK).
- `attention`, `attention_at` — a code and a time when the version needs an administrator's
  attention (§3.3).

**Who writes.** The loader, in the transaction that writes the chunks (column `UPDATE` for
`lease_ingest_rw`, under its existing job-scoped policy). A trigger refuses a current run that
did not succeed or has no chunk with search text, whoever writes. `lease_app_rw` gets no new
grant: it reads the new columns through its existing `SELECT` and city policy.

### 3.1 When a version becomes current

1. The run succeeded and wrote at least one chunk with search text → the run becomes the
   document's `current_run_id`.
2. The document becomes `is_current` unless a **higher** version is current already (a late
   re-processing of an old version does not take the contract back).
3. In every other case nothing changes: queued, running, retryable failure, final failure, or
   success without text all leave the previous current version and run in place.

### 3.2 What reads it

- Search uses chunks of the current run of the current version only. Other chunks stay stored
  and are never returned (nothing is deleted, OPEN-5).
- Contract detail: the page count is the current version's.
- `newer_version_pending` on search results and on the contract detail: a version with a higher
  number than the current one exists. The frontend shows "توجد نسخة أحدث لم تُعالج بعد".
- The evaluation and the smoke run wait for the current flag instead of a page count.

### 3.3 Needs attention

`attention` is set on the document version:

- by `ingest.fail_job` and `ingest.claim_job` when a job ends for good (`failed`,
  `integrity_mismatch`, `dead`), with the job's error class;
- by the loader when a run succeeded without searchable text (`no_searchable_text`).

It is cleared when a run of that version becomes current. The queue (PR-2) lists versions with
an attention code that are the current version or newer than it; an older failed version that a
later version replaced is not listed.

The two job functions run as `lease_ingest_definer`; that role gets `UPDATE (attention,
attention_at)` on `contract_documents` with a policy reachable only from the loader login.

### 3.4 Re-processing target (F-88)

`authz.request_reprocess` keeps targeting the highest version. With the current-version rule this
is what an administrator needs: a newer version that failed is retried, and when the highest
version is current, the current one is re-processed. Listed as a question for the Architect.

## 4. B — registration (F-90)

Two paths in the database (migration 0023), both for the fetch login only:

- `ingest.enqueue_document(...)` registers a **new source item**. If the item ID exists already
  it answers `rejected:item_conflict` and stores nothing (before: it became a new version).
- `ingest.enqueue_version(..., p_previous_etag)` registers a new version of an existing item. The
  caller must name the eTag of the item's latest registered version; an unknown item or another
  eTag is `rejected:item_conflict`. The fetcher knows this value from its own sync state; a
  caller that only guesses an item ID does not.

A known content hash stays `duplicate` on both paths. The development tool takes the item ID
from `--item` (required for every file) and the predecessor from `--replaces-etag`; it no longer
uses the file name.

Not changed: one fetch login. "Owns" is therefore proof of knowledge of the item's state, not a
per-login namespace; separate logins per source are a question for Phase 4b.

## 5. G — small fixes

- **F-89.** The loader rewrites a page's text source and OCR confidence when a run becomes
  current (`UPDATE (text_source, ocr_confidence)` for `lease_ingest_rw`, job-scoped policy).
  The unique key `(document_id, page_number)` stays; no destructive migration.
- **F-95.** `python -m lease_rag.infrastructure.backfill_search_text`: a deployment step run
  with the migration login, idempotent. It fills the search text of chunks that have none and
  then sets the current run and version where the rules of §3.1 hold. The normalization lives in
  Python, so this cannot be a SQL migration. Migration 0022 sets nothing for rows that exist:
  they are found by search again only after this step (section 12).

## 6. C — admin API (PR-2)

Routes (the paths below are behind the `/api` prefix of the proxy, as the existing ones):

| Route | Permission | Notes |
|---|---|---|
| `GET /admin/pending` | `contract:assign_city` | Contracts in the reserved city: provisional number, page count, received date, suggested city with confidence, read contract number with page and confidence. Cursor pages |
| `POST /admin/pending/{contract_id}/confirm` | `contract:assign_city` | Body `{city_id, contract_number}`. `authz.confirm_contract`: one transaction, city and number, audit with old and new values |
| `GET /admin/needs-attention` | `contract:assign_city` | Versions of §3.3 |
| `GET /admin/cities`, `POST /admin/cities`, `PATCH /admin/cities/{city_id}` | `city:manage` | Name, variants, active flag; the reserved city is read-only |
| `GET /admin/users`, `PATCH /admin/users/{user_id}` | `user:manage` or `user:manage_cities` | Active flag (`user:manage`), cities (`user:manage_cities`). No user is created |

- Missing, forbidden and out-of-scope objects give the same `404`. Bodies refuse unknown fields.
- A confirmed number that another contract has → `409` with a neutral message and no identifier.
- A confirmed number may not start with `DOC-` (reserved for provisional numbers).
- New columns: `contracts.number_confirmed_at`, `number_confirmed_by`; `cities.is_active`.
  New `authz` functions run as `lease_authz_definer` and get the column privileges they need;
  `lease_app_rw` gets `EXECUTE` only.
- Differences from `frontend-api-needs.md` §2–§4 are written into that document.

## 7. D — statuses and versions (PR-2)

- `status` on `GET /contracts` and `GET /contracts/{id}` is derived: `renewed` when a contract
  with a confirmed number names this one in `renews_contract_id`; else `expired` when
  `effective_to` is in the past; else `active`. The stored `contracts.status` column is no longer
  read (it stays; nothing is dropped).
- Whether a contract is renewed must be known even when the caller cannot read the new contract.
  An `authz` function answers that for contracts the caller can read; `renewed_by` (ID and
  number) comes from a plain query under RLS, so it is present only when the caller can read the
  new contract.
- `GET /contracts/{id}/versions` (`contract:assign_city`): version number, received date, page
  count, state (`current`, `previous`, `pending`, `needs_attention`). No source path and no
  "modified by" value.

## 8. E — measurement (PR-3)

A development-only generator writes 1,000 synthetic contracts (about 50,000 chunks) into a
separate database of the local container. `POST /search` is measured as a city user and as a
`read_all` user (p50, p95) with `EXPLAIN (ANALYZE, BUFFERS)` of the query. If p95 is at most
300 ms without the GIN index, a migration that drops it is proposed, not applied.

## 9. F — CI and review (PR-3)

- Job `e2e` in `.github/workflows/ci.yml`: compose development stack, frontend Playwright.
  Not part of `ci-summary`. Actions pinned by SHA, no secrets.
- `.coderabbit.yaml`: path filters and path instructions as the prompt lists them.

## 10. Tests

- Database: current only after success with text; failure and no text keep the old version;
  `newer_version_pending`; attention entries; old chunks not searchable; registration onto
  another item refused; pages follow the current run; the backfill.
- API: each admin route — `401`, `403`, `404` for out-of-scope objects with identical bodies,
  `422` for unknown fields, `409` without a leak, audit rows with old and new values; statuses;
  `renewed_by` hidden; cross-city tests for every new route.
- Regression: all existing tests; recall not lower than 0.67 / 1.00 / 1.00 / 1.00.

## 11. Questions for the Architect

1. Re-processing target (§3.4).
2. Nothing sets `renews_contract_id`: `authz.link_renewal` (ADR-0006) is not built and the
   confirmation body has no such field. The status `renewed` is derived and tested, but no route
   can produce it yet.
3. `cities.is_active = false`: built as "not offered and not accepted for a new assignment or a
   new user grant; existing contracts and grants are untouched". Confirm.
4. City variants can be added, not removed (no delete path exists for reference data).

## 12. Results (PR-1)

Built as planned in sections 3 to 5, with these differences:

- **Existing rows are not set by migration 0022.** A test of the repository refuses a migration
  that lifts forced row level security, and reading chunks as the owner needs that. The
  backfill job sets the current run and version of rows that existed before (section 5); a new
  database needs nothing.
- **Page metadata of upgraded rows.** Before 0022 the loader kept the page row of the first
  run of a version (text source, OCR confidence). When the backfill makes a later run of that
  version current, the page row is not rewritten (the old run's page values are not stored
  anywhere), so text source and confidence can describe the earlier run. Only versions that had
  more than one successful run before 0022 are affected; a re-processing request for such a
  version rewrites its pages when the new run becomes current (F-89). Development databases
  hold synthetic data only; recreating them is the simpler fix.
- **The loader writes the contract's identifying values in a fixed order** (field name, page,
  offset) so that the backfill job produces the same search text. Recall is unchanged.
- **Tests.** `tests/db/test_ingest_pipeline.py`:
  `test_a_version_becomes_current_only_when_it_is_loaded_with_text`,
  `test_a_late_run_of_an_old_version_does_not_take_the_contract_back`,
  `test_a_newer_version_that_fails_keeps_the_current_one_and_needs_attention`,
  `test_a_run_without_searchable_text_is_not_current_and_needs_attention`,
  `test_a_first_version_without_text_leaves_the_contract_without_a_current_version`,
  `test_a_job_that_ends_dead_marks_its_version`,
  `test_reprocessing_replaces_the_current_run_and_the_pages_follow_it`,
  `test_f95_the_backfill_fills_search_text_and_records_the_current_run`, and the four
  `test_f90_…` tests. `tests/unit/test_synthetic.py`:
  `test_register_arguments_name_an_item_for_every_file`.
- **Numbers.** 840 tests, coverage 90.9%. 97 policies (three added), three functions added,
  23 migrations. Evaluation: recall@1/@3/@5/@10 = 0.67 / 1.00 / 1.00 / 1.00.
