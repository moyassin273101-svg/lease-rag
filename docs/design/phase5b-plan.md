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

(Question 3 is decided, see below. Question 2 is decided for P-16: `authz.link_renewal`.)

1. Re-processing target (§3.4).
2. Nothing sets `renews_contract_id`: `authz.link_renewal` (ADR-0006) is not built and the
   confirmation body has no such field. The status `renewed` is derived and tested, but no route
   can produce it yet.
3. `cities.is_active = false`: built as "not offered and not accepted for a new assignment or a
   new user grant; existing contracts and grants are untouched". **Decided 2026-12-16 (F-104,
   HANDOFF §4):** confirmed, and extended to every path: `authz.assign_contract_city`,
   `authz.move_contract` (into the city) and `authz.grant_city` refuse it, the loader does not
   suggest it, and the confirmation queue does not show a stored suggestion of it. Contracts of
   the city stay readable for its users and can be moved out by the administrator (audited).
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

## 13. Results (PR-2)

Built as planned in sections 6 and 7 (migration `0024_admin_confirmation.sql`, not
destructive), with these points:

- **Reads stay under RLS.** The queue, the versions that need attention and the version list
  are plain statements of the runtime role. Only what RLS does not open to it goes through a
  function: `authz.list_users`, `authz.list_cities` (spelling variants), `authz.is_renewed`.
- **Changes are one function call each**, so that a refusal changes nothing:
  `authz.confirm_contract`, `authz.update_city`, `authz.update_user`. A new city uses the
  existing `authz.add_city`. `update_user` changes cities through the existing `grant_city`
  and `revoke_city` (no new `DELETE` path), after it checked everything.
- **No new grant for the runtime role** except `EXECUTE` on the six functions. The definer role
  got `UPDATE` on three columns of `contracts`, three of `cities`, one of `users`, and
  `SELECT (display_name)` on `users`; two policies were added (99 in all).
- **A refusal that a function audited is returned, not raised** (`api/errors.error_response`),
  so the audit row is committed with the request.
- **Routes may name several permissions** (`require_any_permission`): the user routes and
  `GET /cities`.
- **`GET /cities`** was added for the queue's city select (frontend-api-needs.md §2).
- **Seed.** A seeded contract with a city counts as confirmed. Two seeded end dates moved into
  the future (`SYN-0002`, `SYN-0006`) so that the data set holds all three statuses.
- **Existing rows** keep `number_confirmed_at` empty (the migration cannot know who confirmed
  them): F-106.
- **Tests.** `tests/db/test_api_admin.py` (54 cases): session and permission on every route;
  the queue and its cursor; `test_a_confirmation_sets_city_and_number_in_one_step_and_is_audited`;
  `test_a_confirmation_of_anything_out_of_reach_is_one_404`; `test_a_number_in_use_is_a_neutral_409`;
  `test_needs_attention_lists_marked_versions_in_the_callers_scope`; the city and user tests
  (`…_refused_cleanly`, `test_each_field_of_a_user_change_needs_its_own_permission`);
  `test_the_status_is_derived_from_the_renewal_and_the_end_date`;
  `test_the_renewing_contract_is_named_only_to_a_caller_who_can_read_it`;
  `test_only_a_confirmed_live_contract_renews`;
  `test_is_renewed_answers_only_for_a_readable_contract`; the two version tests.
- **Numbers.** 894 tests, coverage 91.7%. 99 policies, 53 definer functions, 24 migrations.

## 14. Results (PR-3)

### 14.1 Measurement (F-93)

**Decided 2026-12-16 (Architect, HANDOFF §4):** proposal 2 ("candidates by rarest terms") is
built in P-16, with targets at 50,000 passages of p95 ≤ 300 ms for a city user and ≤ 800 ms for
a read-all user. The GIN index is kept until that measurement decides whether it is dropped.

Data: a separate database instance (a second compose project, removed afterwards), migrated and
seeded, then `python -m lease_rag.dev.loadgen`: 1,000 synthetic contracts over ten cities,
50,000 passages of about 110 words. Tool: `python -m lease_rag.dev.measure_search --runs 20`
(20 measured requests per row after two warm-up requests), on a developer laptop, API and
database on one machine. The city user holds two of the ten cities (10,000 passages); the
read-all user reads all 50,000. Queries: `rare` is a contract number alone; `number` and `name`
add ordinary words; `clause` and `common` are ordinary words only.

**Before** (the statement as merged by P-14, one run each): city user 8.1 to 9.4 s for every
query; read-all user 301 s with the index allowed and 298 s with bitmap scans off. The runtime
role's statement timeout is 5 s, so `POST /search` failed at this size. Cause: the ranking
joined the matched passages to their scores with a nested loop over two CTE scans — quadratic in
the number of matched passages — and an ordinary word matches almost every passage.

**Change** (`infrastructure/repositories.py`, its own commit): the ranking is one pass; a
term's weight comes from a window over its pairs, and the passage text is read for the returned
rows only. Same ranking formula and the same order. All search tests pass; recall@1/@3/@5/@10 is
unchanged at 0.67 / 1.00 / 1.00 / 1.00.

**After** — `POST /search`, wall time in ms:

| user | query | p50 | p95 | results | failed |
|---|---|---|---|---|---|
| city user | rare | 233.6 | 311.0 | 10.0 | 0 |
| city user | number | 344.8 | 417.1 | 10.0 | 0 |
| city user | name | 360.4 | 434.6 | 10.0 | 0 |
| city user | clause | 395.4 | 479.3 | 10.0 | 0 |
| city user | common | 491.9 | 593.3 | 10.0 | 0 |
| read_all | rare | 924.3 | 1094.7 | 10.0 | 0 |
| read_all | number | 1454.7 | 1663.7 | 10.0 | 0 |
| read_all | name | 1507.4 | 1746.3 | 10.0 | 0 |
| read_all | clause | 1630.9 | 2082.4 | 10.0 | 0 |
| read_all | common | 2224.3 | 2443.4 | 10.0 | 0 |

**After** — the statement alone, `EXPLAIN (ANALYZE, BUFFERS)` execution time in ms (`hit` and
`read` are shared buffers of the whole statement):

| user | query | mode | p50 | p95 | GIN used | seq scan | hit | read |
|---|---|---|---|---|---|---|---|---|
| city user | rare | index allowed | 297.6 | 660.8 | no | yes | 151556 | 6067 |
| city user | rare | bitmap scans off | 197.5 | 292.1 | no | yes | 152282 | 5341 |
| city user | number | index allowed | 328.6 | 429.5 | no | yes | 211803 | 4630 |
| city user | number | bitmap scans off | 348.9 | 563.5 | no | yes | 212516 | 3917 |
| city user | name | index allowed | 332.1 | 567.1 | no | yes | 212648 | 3185 |
| city user | name | bitmap scans off | 373.1 | 488.7 | no | yes | 213382 | 2451 |
| city user | clause | index allowed | 407.8 | 517.1 | no | yes | 243327 | 1743 |
| city user | clause | bitmap scans off | 436.5 | 538.4 | no | yes | 244031 | 1039 |
| city user | common | index allowed | 604.7 | 817.2 | no | yes | 274308 | 335 |
| city user | common | bitmap scans off | 466.2 | 635.4 | no | yes | 274643 | 0 |
| read_all | rare | index allowed | 1014.3 | 1291.0 | no | yes | 742088 | 6043 |
| read_all | rare | bitmap scans off | 942.0 | 1161.3 | no | yes | 742145 | 5986 |
| read_all | number | index allowed | 1453.2 | 1778.7 | no | yes | 1036171 | 5996 |
| read_all | number | bitmap scans off | 1469.7 | 1786.9 | no | yes | 1036178 | 5989 |
| read_all | name | index allowed | 1563.2 | 1982.4 | no | yes | 1033166 | 6001 |
| read_all | name | bitmap scans off | 1524.1 | 1898.2 | no | yes | 1033170 | 5997 |
| read_all | clause | index allowed | 1702.0 | 2039.5 | no | yes | 1179304 | 5978 |
| read_all | clause | bitmap scans off | 1734.8 | 1908.8 | no | yes | 1179303 | 5979 |
| read_all | common | index allowed | 2198.5 | 2568.5 | no | yes | 1327222 | 5981 |
| read_all | common | bitmap scans off | 2345.8 | 2566.0 | no | yes | 1327226 | 5977 |

[exited with code 0]

What the numbers say:

- **The GIN index is never used**, as F-93 expected: every plan scans `contract_chunks`
  sequentially, with bitmap scans allowed or not, and the two modes do not differ beyond noise.
- **p95 is above 300 ms in both modes** (one row at 292 ms). By the rule of the prompt the
  index is therefore **not** proposed for dropping on these numbers: without the index the
  target is not met either. The index gives nothing and costs writes; it is the statement that
  must get faster first.
- **The cost is now linear in the passages the caller can read**: about 30 to 50 microseconds
  per passage, most of it reading each stored `tsvector` several times (the match, the density,
  one test per query term). A read-all search takes 1 to 2.5 s.

Proposal for the Architect (nothing of it is built):

1. Keep the index until the statement meets the target without it; then drop it in a
   `*.destructive.sql` migration.
2. To reach 300 ms: rank only candidate passages chosen by the rarest query terms (ordinary
   words then only add to the score of those), or keep per-term statistics so that words that
   occur in most passages are left out of the match. Both change what is returned for a query
   of ordinary words only, so they need a decision and a recall check.
3. No `SECURITY DEFINER` search function was written or is proposed.

### 14.2 CI and review (F-76)

- `.github/workflows/ci.yml`: job `e2e` starts the compose development stack (credentials
  generated on the runner), the Vite dev server, and runs the Playwright suite with the seeded
  user names. It is not in `ci-summary`. Actions are pinned by SHA (the two the workflow already
  used); no secret. actionlint and zizmor report nothing.
- `.coderabbit.yaml`: language `ar` (supported by the schema), automatic review of every pull
  request to `main` with no pause after several pushes, path filters, path instructions. The
  schema has no setting for the size of a pull request.

### 14.3 Tests and numbers

`tests/db/test_loadgen.py` (3), `tests/unit/test_measure_search.py` (6). 903 tests,
coverage 89.7% (the measurement tool itself needs the generated database and is covered in
part).

