# Lease-RAG — Database Security Architecture

| | |
|---|---|
| Status | **Partly implemented (Phase 3a, P-12)** for a local development database with synthetic data: roles, core schema, RLS, `authz` functions — see [Implementation status](#implementation-status-phase-3a). Everything else is design. No production environment exists |
| Phase | Phase 3a — database and authorization (local development only) |
| Scope | PostgreSQL + pgvector data layer for ~1,000 Arabic lease contracts |
| Companion | [rbac-authorization.md](rbac-authorization.md) — RBAC model, entities, API enforcement |
| Guidance used | OWASP ASVS (V4 Access Control, V5 Validation, V7 Logging, V8 Data Protection), OWASP Database Security Cheat Sheet, PostgreSQL security documentation, CIS PostgreSQL Benchmark (where applicable) |

SQL in this document is **illustrative**. It shows intent and is not a migration. The real
statements are the files in `migrations/`; where they differ from an example here, the migration
and [the Phase 3a plan](../design/phase3a-plan.md) are right.

Items marked **[OPEN-n]** depend on a business decision listed in [section 16](#16-open-business-decisions).

---

## Implementation status (Phase 3a)

Built by P-12 for a **local development database** (Docker, synthetic data). Details, tables,
policies, and the test map are in [docs/design/phase3a-plan.md](../design/phase3a-plan.md).

**What exists**

- PostgreSQL 17 with pgvector from a pinned image; `scram-sha-256` only; the port bound to
  `127.0.0.1`.
- The roles of section 4, plus two `NOLOGIN` roles that own the `SECURITY DEFINER` functions
  (below). `lease_ingest` and `lease_fetch` exist as placeholders: no password, no privilege.
- Tables: `users`, `roles`, `permissions`, `role_permissions`, `user_roles`, `cities`,
  `city_variants`, `user_cities`, `contracts`, `contract_pages`, `city_suggestions`, `audit_log`,
  `sessions`, `auth_failures`, `rate_limit_state`, and `migrate.schema_migrations`. Every one has
  RLS enabled **and** forced.
- The `authz` functions for login, sessions, roles, city grants, a contract's city, and the city
  list; `maint.purge_expired`.
- A migration runner (plain SQL files, checksums, destructive statements refused by default).

**Not built yet** (so nothing here is claimed for them): documents, fields, chunks, embeddings and
their indexes; ingestion and its roles' privileges; renewal links; archiving; chat tables; TLS;
backups; encryption at rest; any production or staging environment. Per rule 14 of `CLAUDE.md`,
the only controls verified are those the tests check in the local container and in CI.

**Where the implementation refined this document**

| Topic | This document said | Implemented |
|---|---|---|
| Owner of the `SECURITY DEFINER` functions | "a `NOLOGIN` role" | Two roles: `lease_authz_definer` owns `authz.*`, `lease_maint_definer` owns `maint.*`. Neither is the table owner, so a function has exactly the table privileges granted to its role |
| RLS and the definer roles | Not addressed | Because of `FORCE` and no `BYPASSRLS` anywhere, the definer roles need policies of their own. Their predicate is `pg_has_role(session_user, 'lease_app_rw', 'MEMBER')` (for `maint`: `lease_maint_x`, plus the expiry condition): the row is reachable only inside a function that was called by a member of the runtime group. No policy is `USING (true)`. **To confirm by the Architect** |
| Table owner | Owns everything | Owns everything and has **no policy** (except on its own bookkeeping table), so under `FORCE` even the owner reads and writes no application row. The development seed lifts `FORCE` and sets it again inside one transaction. How the **first production administrator** is created is not designed yet |
| User context (§5.3) | `current_setting('app.user_id', true)::uuid` | `NULLIF(current_setting('app.user_id', true), '')::uuid`: on a pooled connection the setting is an empty string, not `NULL`, after a transaction that had set it |
| A contract without a city | `city_id` nullable was one option | A reserved system city with a fixed ID; `city_id` is `NOT NULL`. `CHECK` constraints keep that city out of `user_cities`, `city_variants`, and suggestions |
| Results of `authz` functions | Not addressed | A result code (`ok`, `denied:…`, `rejected:…`) instead of an exception, so the audit row of a refusal commits with the caller's transaction |
| Sessions | Server-side | `sessions` holds the SHA-256 of the cookie value; `lease_app` has no privilege on the table and reaches it only through `authz` functions |
| Rate limits (ADR-0010) | Table in PostgreSQL | Failed logins: 5 in 15 minutes per subject (HMAC), in `auth_failures`. API requests per user: fixed one-minute window in `rate_limit_state`; the default of 120 per minute is a development assumption, **not** an ADR-0010 value |
| Writes through `SECURITY DEFINER` functions or direct grants (F-124, Architect decision 2026-12-20) | Not addressed | `SECURITY DEFINER` functions are required for writes to tables with contract-derived data or with cross-user effects. Per-user counter tables with own-rows RLS (`ENABLE` and `FORCE`) may use direct grants: `rate_limit_state` (0006) and `chat_limit_state` (0028) hold per-user counters only, no contract-derived data; `lease_app_rw` has `SELECT, INSERT, UPDATE` on its own rows and no `DELETE`. **Second exception (F-151, Architect decision 2026-12-31): the chat archive** (0038: `chat_conversations`, `chat_messages`, `chat_message_sources`, `chat_message_scope_cities`), although it holds contract-derived data: owner-only policies with `ENABLE` and `FORCE`, column grants, no `UPDATE` on messages, sources or scope, `DELETE` on the user's own conversations only. Accepted residual risk: a user can keep their own conversations longer than 90 days. No other table with contract-derived data may be written directly |
| Grants and policies | In the migration that creates the table | All in one migration (`0006`), after the tables: one place to review. Tables are created with RLS enabled and forced, so no table is ever open in between |

## Implementation status (Phase 3b)

Built by P-13 on top of Phase 3a, again for the **local development database** only. Details,
policies, query plans, and the test map are in
[docs/design/phase3b-plan.md](../design/phase3b-plan.md).

**What exists in addition**

- Tables `contract_documents` (versions and provenance), `ingestion_jobs`, `extraction_runs`,
  `contract_fields`, `contract_chunks`; `contract_pages` now belongs to a document version.
  `chunk_embeddings` is **not** created (Phase 5). Every table has RLS enabled and forced.
- `lease_ingest_rw` / `lease_ingest` with the job-scoped policies of §5.4, acting as the service
  principal; the job functions `ingest.claim_job`, `heartbeat_job`, `finish_job`, `fail_job`
  (owner `lease_ingest_definer`). `ingest.enqueue_document` and the fetcher roles' privileges are
  **not** built (Phase 4).
- Archiving through `authz.archive_contract` / `unarchive_contract`: the `archived` flag reaches
  every derived row through the composite foreign key; archived rows are hidden from city users
  and the assignment queue, readable by `contract:read_all` and `contract:archive` holders.
  An archived contract cannot be assigned, moved, or re-processed.
- **No `DELETE` path for contract data**: no role holds `DELETE` on a contract or derived table,
  and no policy allows it (test T47). Deleting a contract is a future, separately designed
  procedure.
- `authz.request_reprocess` (one job per call, idempotent while a job is open).
- First administrator: `lease_bootstrap` / `lease_bootstrap_x` and the functions
  `authz.bootstrap_administrator`, `bootstrap_grant_read_all`, `bootstrap_revoke_read_all` (owner
  `lease_bootstrap_definer`). The role catalogue (administrator, reader_all, city_reader,
  ingestion_service) is fixed reference data with fixed IDs (migration 0013).
- Login abuse limits: per subject (5 failures in 15 minutes) and per source address (20), plus a
  global circuit (more than 50 failures in 5 minutes answers `429` to failing logins for the rest
  of that window and the next). Failed logins are aggregated into one audit row per subject and
  15-minute window by the purge, not audited per attempt.
- Maintenance worker (compose service `worker`) running `maint.purge_expired()` every 5 minutes.
- Reads allowed only by `contract:read_all` are audited (OPEN-16, T51).

**Bootstrap procedure for production** (the tool and functions exist; no production environment
exists yet, so the procedure itself is not verified there):

1. The operator gives `lease_bootstrap` a password for this session only, as part of the one-time
   superuser setup of §4. (In development the init script sets it from `.env.dev`.)
2. From a machine that can reach the database, with `LEASE_DB_BOOTSTRAP_PASSWORD` set only in
   that shell, run
   `python -m lease_rag.infrastructure.bootstrap administrator --email … --display-name …`
   (compose: `docker compose run --rm bootstrap administrator …`). It succeeds only while no
   active user holds `user:manage`; afterwards it answers `rejected:administrator_exists`.
3. If OPEN-16 applies, `grant-read-all --email …` for that administrator. This is the **only**
   way `contract:read_all` is granted; administrators cannot grant it through `authz.grant_role`.
4. Remove the `lease_bootstrap` password again (`ALTER ROLE lease_bootstrap PASSWORD NULL`) and
   clear the shell. Every call is audited; the tool prints result codes only, never the address.

**Where Phase 3b refined this document**

| Topic | This document said | Implemented |
|---|---|---|
| Job-scoped branch (§5.4) | Correlated per row | A hashed subplan over open jobs, evaluated once per statement ([plan §12](../design/phase3b-plan.md#12-query-plans)) |
| Reserved city on update | `WITH CHECK (city_id <> UNASSIGNED)` on the update policy | A trigger `contracts_never_back_to_unassigned`, which also binds the owner |
| Loader deletes | `DELETE` on derived tables | No `DELETE`: re-processing adds rows under a new extraction run |
| Failed-login audit | Every call audited | Successes audited per call; failures aggregated per subject and window (F-51) |
| Rate limit value | 120/min was a development assumption | ADR-0010 addendum: 120 requests per minute per user, fixed window; chat 10 per minute |

## Implementation status (Phase 4)

Built by P-14 (PR-B) for the **local development database** and **synthetic contracts** only.
Details and the test map are in [docs/design/phase4-plan.md](../design/phase4-plan.md).

**What exists in addition**

- `ingest.enqueue_document` (migration 0019, owner `lease_ingest_definer`): the only way a
  document enters the database, and the only thing the login `lease_fetch` (group
  `lease_fetch_x`) can do there (T38). It takes the source's provenance values and the content
  hash; it cannot set a city, a contract number, a status, or any authorization data; it returns
  `new_contract`, `new_version`, `duplicate`, or `rejected:invalid_argument`. The definer's new
  privileges are usable only inside a call made by a member of `lease_fetch_x`.
- A new contract starts in the reserved city with the provisional number `DOC-<16 hex digits of
  the content hash>` (OPEN-23).
- The loader may read the city list: column `SELECT` on `cities (id, name_ar, is_system)` and
  `city_variants (city_id, variant)` for `lease_ingest_rw`, with a policy on `contract:ingest`.
  City names are reference data; this is what the city **suggestion** (M5) needs. Nothing else of
  the loader's access changed: contract data stays job-scoped (T31).
- Stage A (ADR-0004, ADR-0009) as three containers from one image (`Dockerfile.ingest`, uid
  10001): no network (`network_mode: none`), no credential variable, read-only root file system,
  tmpfs `/tmp`, all capabilities dropped, and one volume (the scratch directory). Each step runs
  in a fresh process with a time limit and an environment of two variables. Verified on running
  containers by `scripts/ci/ingest_smoke.sh` (CI and locally) and declared in T16.
- Stage B loader as `lease_ingest`: validates every Stage A result against a strict schema with
  size limits, cross-checks the page counts of A0 and A1 and the pages produced and the content
  hash against the job's (`integrity_mismatch` otherwise, nothing loaded, T22), and writes the
  extraction run, pages, fields, chunks, and the city suggestion in one transaction. Fields and
  chunks carry the document version, the run, the page, and character offsets. No machine-read
  value is marked verified (T32).
- Logs of the loader, the sandboxes, and the register tool hold job IDs, counts, and result codes;
  audit rows of `sync.document` hold the result code, the version, and the job ID — no path, no
  file name, no person's address.

- The loader takes a worker label of its own per process (the configured label plus a random
  part), because the job functions compare the label: a replaced or second loader cannot renew,
  fail, or finish another process's claim. Every attempt gets a scratch directory with a new
  name, so a step left from an earlier attempt cannot publish into it. A directory left by a
  loader that was stopped hard is removed by a running loader once it is older than the Stage A
  time limit plus one lease (about 35 minutes with the defaults); until then, and while no
  loader runs, the copy of the PDF and the intermediate text stay on the scratch volume.
- In `compose.yaml` the loader and the register tool are on a network without a route out
  (`internal: true`), shared only with the database (ADR-0007). This is the development
  declaration, checked by a test on the file; no production network exists yet.
- The loader opens a Stage A result without following a link and without waiting, and reads it
  only if it is a regular file: a sandbox cannot stall the loader with a FIFO at that path.

**Not built, and limits to know**

- The Graph fetcher (Phase 4b; OPEN-17, OPEN-18) and file storage for production (OPEN-8): in
  development the files are in a compose volume, written by the register tool, read-only for the
  loader.
- The three sandboxes share the scratch volume and one uid, so a compromised step could read or
  change the files of another job that is in flight (finding F-80). The loader's schema
  validation and cross-checks limit what a changed result can do; a per-job mount needs an
  orchestrator that starts one container per job, which this phase did not build. For the same
  reason the A0 and A1 results are not independent evidence: a compromised step can write both.
  **Release blocker (Architect, 2026-12-15):** accepted for development with synthetic data
  only; isolation per job and per step is required before any real contract.
- The job functions do not check a claim generation, only the job, the worker label, and a live
  lease (F-84). Unique labels per process cover replaced and duplicated loaders.
- A new document version becomes the contract's latest version when it is registered, before
  Stage A has validated it (F-88); pages are kept per document version, so a re-processing run
  does not replace their text source and OCR confidence (F-89); whoever holds the `lease_fetch`
  credential can register a new version for any existing source item (F-90). All three need a
  decision before the Graph fetcher (Phase 4b).
- No embedding and no model call (Phase 5).

**Keyword search (Phase 5a, P-14 PR-C)**

- Migration 0020 adds `search_text` and the generated `search_tsv` to `contract_chunks`. No new
  grant, policy, or function: search reads chunks as `lease_app` through the existing policy, so
  it returns only rows the caller may read (T6 at the API). The search text is a normalized copy
  of contract text and is as sensitive as the chunk.
- Term weights are counted over the caller's visible rows only, so the order of results does not
  depend on chunks of other cities (tested).
- The query text is not written to the application log or the audit log; reads allowed only by
  `contract:read_all` are audited per contract with operation `search` (T51).
- Migration 0021 allows a second limit name, `search`, in `rate_limit_state` (same own-rows
  policy). It is named `*.destructive.sql` because it replaces a CHECK constraint.
- The GIN index is not used under row level security (F-93); the sequential scan is correct and
  fast at development size, unmeasured at the target size.

## Implementation status (Phase 5b)

Built by P-15 (PR-1, PR-2) for the **local development database** and **synthetic contracts** only.
Plan and details: [docs/design/phase5b-plan.md](../design/phase5b-plan.md).

- **Current version and run** (migration 0022, F-97, F-88). `contract_documents` records which
  run of a version counts (`current_run_id`) and which version of a contract counts
  (`is_current`, at most one per contract). The loader sets both in the transaction that writes
  the chunks, and only for a run that succeeded and wrote searchable text; a trigger refuses
  anything else, whoever writes. Search and the contract detail read these columns. Chunks of
  other versions and runs stay stored and are not returned; nothing is deleted.
- **Administration (PR-2, migration 0024).** City and number of a waiting contract are confirmed
  by `authz.confirm_contract` in one transaction, with an audit row that holds the old and the
  new value of both. Cities and users change through `authz.update_city` and
  `authz.update_user`. A deactivation deletes the user's sessions in the same transaction, and it
  and `authz.revoke_role` take one transaction-level advisory lock before refusing a change that
  would leave no active user with `user:manage` (`last_manager`), so two concurrent changes cannot
  both pass that check. The lists that RLS does not open to the runtime role
  (`authz.list_users`, `authz.list_cities`) return nothing to a caller without the permission.
  `authz.is_renewed` answers only for a contract the caller can read. `lease_app_rw` got
  `EXECUTE` on these functions and no table privilege; `lease_authz_definer` got column-level
  `UPDATE` on `contracts` (number and its confirmation), `cities` (names, active flag) and
  `users` (active flag), plus column-level `SELECT (display_name)` on `users` for the user list,
  with policies that exclude the reserved city and service principals.
- **No new grant for the runtime role.** `lease_app_rw` reads the new columns through its
  existing `SELECT` on `contract_documents` under the city policy. It still cannot read
  `extraction_runs` or `ingestion_jobs`.
- **New privileges, ingestion side only.** `lease_ingest_rw`: `UPDATE` on four columns of
  `contract_documents` and two of `contract_pages` (job-scoped policies). `lease_ingest_definer`:
  `UPDATE (attention, attention_at)` on `contract_documents`, reachable only from the loader
  login, and `SELECT (source_etag)` for the version check.
- **Needs attention.** `ingest.fail_job` and `ingest.claim_job` mark a document version when its
  job ends for good; the loader marks a run without searchable text. The mark is cleared when a
  run of that version becomes current.
- **Registration** (migration 0023, F-90). `ingest.enqueue_document` registers a new source item
  and refuses an item ID that exists. `ingest.enqueue_version` registers the next version and
  needs the eTag of the item's latest registered version. Content that is already registered
  answers `duplicate` first, before the item ID or the eTag is looked at; otherwise both answer
  `rejected:item_conflict` for every mismatch. The fetch login can execute these two functions
  and nothing else.
- **Backfill** (F-95). `python -m lease_rag.infrastructure.backfill_search_text` runs with the
  migration login as the owner role, in one transaction in which row level security of four
  tables is not forced for the owner. It is a deployment step, not part of the runtime.

Not verified, because no such environment exists: anything outside the local development
database.

## Implementation status (P-23 uploads)

Built for the **local development database** and **synthetic contracts** only. Design:
[docs/design/p23-uploads-design.md](../design/p23-uploads-design.md) (section 11: as built).

- **Migration `0037_uploads.destructive.sql`.** Three drops, each replaced in the same
  transaction: the unique constraint on `contract_documents.content_sha256` (now a unique
  index over documents that are not rejected); the open-job index on the content hash (now one
  open job per document); the check on the job kind (re-added with `upload`).
- **`app.uploads`**: RLS `ENABLE` and `FORCE`. The runtime role has no privilege and no policy
  on it: a user's own uploads are read through `authz.list_uploads` and `authz.get_upload`
  only. Rows are written by `authz.submit_upload` (as the
  user, after the checks) and changed by the mover's functions and the administrator's
  decision. Foreign keys and the policy column are indexed.
- **Document marks.** `awaiting_decision`, `rejected_at`, `rejected_by` and `is_current`
  exclude each other by check constraints. The loader never makes a waiting or rejected version
  current, also not after a reprocess. `authz.request_reprocess` takes the highest version that
  was not rejected only when it has no current run or its last finished job failed, otherwise
  the current version;
  `authz.request_page_image_backfill` takes current documents only.
- **The mover login** `lease_mover` (group `lease_mover_x`): three functions, no table. The
  functions run as `lease_ingest_definer` under policies gated by membership of
  `lease_mover_x`, and audit themselves (`upload.scan`, `upload.store`).
- **The decision** (`authz.accept_upload`, `authz.reject_upload`): permission
  `contract:assign_city`, the same `404` for unknown and unreadable, audited
  (`upload.accept`, `upload.reject`). An administrator may decide their own upload.
- **Counts after 0037:** 131 policies; 104 functions in the catalog test of the `authz` and
  `ingest` schemas (17 new: 13 in `authz`, 4 in `ingest`).
- **Scan.** The mover moves nothing without a scanner that answers with signatures at most
  7 days old. `LEASE_UPLOAD_SCAN=off` is refused outside development and marks every audit row
  `skipped`. **The real scanner is postponed (project lead, 2026-12-28) and not verified:**
  its image is pinned in `compose.yaml`, was not pulled and never ran; only a fake clamd
  socket was tested. The development stack runs with the scan off. F-140 stays open and blocks
  real data.

Not verified, because no such environment exists: anything outside the local development
database.

## Implementation status (P-24 chat archive)

Built on `feat/chat-archive` (migration 0038; design and API contract:
[p24-chat-archive-design.md](../design/p24-chat-archive-design.md)). Not merged yet.

- **What is stored.** A user's saved conversations: the question, the answer as it was sent
  after grounding, its `results` events, one row per contract the answer shows, and the cities
  the answer was computed over. Never the prompt, the passages, a snippet or raw model output.
  Nothing is stored unless the request says `"save": true`.
- **Owner only.** Four tables with `ENABLE` and `FORCE`; every policy of the runtime role is
  `owner_user_id = the context user`. There is no administrator, read-all or operator branch,
  and no endpoint that reads another user's conversation.
- **Contract-derived data (rule 8).** On every read, and before a stored turn is given to the
  model as history, an answer is shown only while the owner can still read every contract it
  shows (under the contracts' own RLS) and still holds the whole scope it was computed over
  (every city of then, or `contract:read_all` for a read-all answer). Otherwise the whole
  answer is hidden. Hiding deletes nothing: the answer returns when the access returns.
- **Retention.** 90 days from the last message, held by a check constraint and deleted by
  `maint.purge_expired`; deleted by a trigger when the owner is deactivated; deleted by the
  owner at any time. The purge role sees `id` and `expires_at` of expired conversations only,
  the authorization role `id` and `owner_user_id` of an inactive user's conversations only.
- **DELETE for the runtime role.** `lease_app_rw` may delete rows of `app.chat_conversations`
  (the caller's own, by RLS). It is the only table the runtime login can delete from.
- **Not controlled by RLS:** the database owner, a superuser and backups read these tables like
  every other table. Backups keep a deleted conversation for up to 30 days. No column
  encryption (OPEN-29 decision).
- **Logs and audit** hold IDs and counts only: no title, question or answer.

## 1. Data classification

Everything derived from a contract carries the classification of the contract.

| Data | Classification | Note |
|---|---|---|
| Original PDF | Confidential | Legal document, may contain personal data |
| Extracted Arabic text | Confidential | Full copy of the contract |
| Structured fields (parties, rent, dates) | Confidential | Likely personal data (names, IDs, addresses) |
| Chunks | Confidential | Verbatim contract fragments |
| Embeddings | Confidential | **Not anonymous.** Text can be partially reconstructed from embeddings, and similarity queries leak content |
| Processing / extraction metadata | Internal | May contain file names and error text quoting the contract |
| Chat sessions and query history | Confidential | Questions and answers quote contract content |
| Users, cities, city grants, roles, permissions | Restricted | Controls who sees what |
| Source provenance (source item id, path, last-modified time and by) | Internal | From the sync source ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)); paths and names may reveal parties |
| Audit log | Restricted | Tamper-resistance required |

The contracts are Saudi lease contracts, so the Personal Data Protection Law (PDPL) probably applies.
That must be confirmed with legal **[OPEN-7]**.

## 2. Security principles and how they apply

| Principle | Applied as |
|---|---|
| Least privilege | Four separated roles (six if the proposed loader and fetcher roles are adopted, section 4); the runtime role holds DML only on the tables it needs |
| Defense in depth | API authorization **and** PostgreSQL RLS enforce the same boundary independently |
| Secure by default | New tables get RLS enabled and no grants until explicitly added |
| Deny by default | No policy match = no rows. Missing user context = no rows |
| Separation of duties | Owner, migrator, runtime, reporting, loader, and fetcher (if adopted) never share credentials |
| Data minimization | Only fields needed for retrieval and answering are extracted and stored **[OPEN-6]** |
| Secure configuration | localhost binding in dev, TLS in production, SCRAM authentication, timeouts |
| Auditable access | Authorization events and administrative actions are logged without contract content |

## 3. Authorization and isolation model

Decided 2026-12-13 by the project lead: **single organization**
([ADR-0001](../adr/0001-single-organization.md)) and **city-based access**
([ADR-0008](../adr/0008-city-based-access.md), which supersedes the department scope of
[ADR-0002](../adr/0002-department-based-access.md)). Schema details are final only in Phase 3.

- The system uses permission-based RBAC (see [rbac-authorization.md](rbac-authorization.md)).
  RBAC decides *what operation* a user may perform.
- City grants decide *which contracts* the operation may touch. A contract has at most one city,
  the **property** city (`contracts.city_id`, `NOT NULL`; a reserved system city marks unassigned
  contracts, below). A user may hold many
  cities (`user_cities`, many-to-many).
- A user may read a contract only if they are **active** and either the contract's city is one of
  their cities or they hold the permission `contract:read_all`. A user with no city sees no
  contracts unless they hold `contract:read_all`. An inactive user sees nothing.
- `contract:read_all` is read-only: it widens `SELECT` policies only. Write policies use the
  city branch alone (§5.4).
- There is no tenant model and no `organization_id` (ADR-0001).
- Knowing a contract ID, contract number, or city ID grants nothing. A city is never taken from a
  file path or from a client-supplied value.

**Unassigned contracts** (decided P-09, D-23). `contracts.city_id` is `NOT NULL`. A contract
created by the folder sync ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)) references a
**reserved system city** (for example `cities.is_system = true`, code `UNASSIGNED`). That city can
never be granted to a user: `authz.grant_city` rejects system cities. Its contracts are visible
only to holders of `contract:read_all`, to admins holding `contract:assign_city` (`SELECT` only),
and to the service principal while an open ingestion job exists for the contract (§5.4). The
system stores a city **suggestion** (method, text-layer or OCR source, confidence); it is applied
only when an admin confirms or corrects it through `authz.confirm_contract` (city and number
together) or `authz.assign_contract_city` (city alone, number already confirmed) (§4). Automatic
assignment exists as a capability and is disabled by configuration; the conditions for enabling it
are in ADR-0008 (**[OPEN-21]**). If ever enabled it may only move `UNASSIGNED` → city, never
city → city.

**Derived data follows the contract.** Every contract-derived child table carries `contract_id`
**and** `city_id`, with a composite foreign key `(contract_id, city_id)` →
`contracts (id, city_id)` `ON UPDATE CASCADE`, and `contracts` has `UNIQUE (id, city_id)`.
Moving a contract to another city moves all its derived rows in the same transaction; the
change takes effect on the next query. Assignments, moves, and city grants go only through the
`authz` functions ([rbac-authorization.md §6](rbac-authorization.md#6-who-can-change-authorization-data)).
Because unassigned contracts carry the reserved city instead of `NULL`, the composite foreign key
is always enforced, and the **first** assignment is an ordinary move `UNASSIGNED` → city through
the same cascade (architecture ARCH-11, decided).

**Renewals** ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)). A renewal is a new contract
row linked to its predecessor (`renews_contract_id`). Each contract in a chain is authorized on
its own: a user may see only part of a chain.

> Superseded by ADR-0002: the per-contract grant table `contract_access` (earlier baseline) is
> removed from the v1 design. Per-contract and temporary grants are deferred; adding them needs a new ADR.
>
> Superseded by ADR-0008: `departments`, `users.department_id`, and `contracts.department_id`
> (ADR-0002) are replaced by `cities`, `user_cities`, and `contracts.city_id`.

## 4. Database roles and privileges

Privileges are held by `NOLOGIN` group roles. Login roles are members and hold nothing directly.

| Role | Type | Purpose | Key attributes |
|---|---|---|---|
| `lease_db_owner` | Group, `NOLOGIN` | Owns the database, schemas, and all objects | `NOSUPERUSER NOCREATEROLE NOBYPASSRLS`. Cannot connect. Never in any application config |
| `lease_migrator` | `LOGIN` | Runs reviewed migrations | `NOINHERIT` member of `lease_db_owner`; migrations run `SET ROLE lease_db_owner` so objects are owned by the owner role. Credentials exist only in the migration pipeline |
| `lease_app_rw` | Group, `NOLOGIN` | Runtime privilege set | `SELECT/INSERT/UPDATE/DELETE` on specific tables only. Column-level `SELECT` on the access-lookup columns (rules below), no write on them. No `INSERT` on `contracts` or on the ingestion job table in v1: contracts and jobs are created by the folder sync ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md); architecture ARCH-9). No DDL |
| `lease_app` | `LOGIN` | FastAPI runtime | Member of `lease_app_rw`. `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`. Owns nothing |
| `lease_ro` | Group, `NOLOGIN` | Reporting privilege set | `SELECT` on approved tables/views only |
| `lease_readonly` | `LOGIN` | Approved reporting | Member of `lease_ro`. `NOBYPASSRLS`. `default_transaction_read_only = on`. Created only if a reporting need is confirmed **[OPEN-9]** |
| `lease_ingest_rw` | Group, `NOLOGIN` | **Built (P-13)** as below, except: no `DELETE` anywhere, and no `chunk_embeddings` yet (Phase 5). Loader privilege set | `SELECT` on `contracts` and `contract_documents`, with column-level `UPDATE` only on document provenance and version columns and on contract flag columns (for example `source_missing`); `SELECT/INSERT/UPDATE/DELETE` only on `contract_pages`, `contract_fields`, `contract_chunks`, `chunk_embeddings`, and `extraction_runs`; on the ingestion job table (not named yet, architecture ARCH-9) `SELECT` plus column-level `UPDATE` on claim/status/progress columns only, never `submitted_by` or `contract_id`; column-level `SELECT` on the access-lookup columns (rules below); `INSERT` on the audit table. No `INSERT` on `contracts`, `contract_documents`, or the job table (only `ingest.enqueue_document` and `authz.request_reprocess` create them). No DDL, no access to chat tables, no write on RBAC tables, `cities`, `user_cities`, `contracts.city_id`, or the access-lookup columns. Gets its own policies per command, only for the commands granted here; its predicate is the **job-scoped** branch of §5.4, never the city or `contract:read_all` branch |
| `lease_ingest` | `LOGIN` | **Built (P-13)**, development only. Loader: ingestion Stage B ("load") only, outside the API process | Member of `lease_ingest_rw`. `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`. Owns nothing. Holds **no Graph credential** and has **no internet egress** (decided P-09, D-26). Stage A (steps A0 validate, A1 parse/render, A2 OCR) runs in separate sandboxes and holds **no** database credentials ([ADR-0004](../adr/0004-mixed-pdfs-sandboxed-stage-a.md), architecture §4). Stage B fails a job with status `integrity_mismatch` and loads nothing if the A0 page count differs from the pages produced by A1/A2. Acts as the service principal (below); what it may touch is decided by the job it has claimed, not by a city (§5.4). Credentials exist only in the Stage B worker |
| `lease_bootstrap_x` | Group, `NOLOGIN` | **Built (P-13).** First-administrator privilege set | `EXECUTE` on the three `authz.bootstrap_*` functions only; no table privilege |
| `lease_bootstrap` | `LOGIN` | **Built (P-13).** One-time bootstrap tool | Member of `lease_bootstrap_x`. Password set only for a bootstrap session, then removed (procedure above) |
| `lease_mover_x` | Group, `NOLOGIN` | **Built (P-23).** Mover privilege set | `EXECUTE` on `ingest.received_uploads()`, `ingest.store_upload(...)`, `ingest.reject_upload(...)` and `USAGE` on schema `ingest`; no table privilege, no other function |
| `lease_mover` | `LOGIN` | **Built (P-23).** The mover: takes uploads from the quarantine to the scanner and the store | Member of `lease_mover_x`. `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`. Owns nothing. Learns of an upload only its ID, hash, size and time: no uploader, no file name, no city |
| `lease_fetch_x` | Group, `NOLOGIN` | **Proposed.** Fetcher privilege set (decided P-09, D-26) | `EXECUTE` on `ingest.enqueue_document(...)` and nothing else: no `SELECT`, `INSERT`, `UPDATE`, or `DELETE` on any table, no other function |
| `lease_fetch` | `LOGIN` | **Proposed.** Fetcher: the folder-sync process that talks to Microsoft Graph | Member of `lease_fetch_x`. `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`. Owns nothing. Holds the Graph certificate; network egress only to Microsoft Graph endpoints and the database. Cannot read contract data: a compromise of the fetcher exposes no stored contract |

Rules:

- The PostgreSQL superuser is used only for one-time bootstrap (create roles, create database,
  install the `vector` extension if the installed version is not marked trusted). It never appears
  in application or migration configuration.
- `REVOKE ALL ON DATABASE … FROM PUBLIC`, `REVOKE CREATE ON SCHEMA public FROM PUBLIC`, and
  `REVOKE EXECUTE ON ALL FUNCTIONS … FROM PUBLIC` for application schemas. Application objects live
  in a dedicated schema, not `public`.
- `ALTER DEFAULT PRIVILEGES` is set so new objects get **no** grants automatically. Every grant is
  an explicit line in a reviewed migration.
- `lease_app` has no `CREATE` on any schema, no `TRUNCATE`, no `REFERENCES`, no `TRIGGER`.
- `lease_app` has no write privilege on `roles`, `permissions`, `role_permissions`, `user_roles`,
  `cities`, `user_cities`, `users.is_active`, `contracts.city_id`, or
  `contracts.renews_contract_id` (a contract starts in the reserved `UNASSIGNED` city; assignment, moves, and
  renewal links go through the `authz` functions).
  See [rbac-authorization.md §6](rbac-authorization.md#6-who-can-change-authorization-data).
- **Access-lookup columns.** `lease_app_rw` and `lease_ingest_rw` get column-level `SELECT` on
  exactly the columns the access predicates read (§5.4): `users (id, is_active)`,
  `user_cities (user_id, city_id)`, `user_roles (user_id, role_id)`,
  `role_permissions (role_id, permission_id)`, `permissions (id, code)`. RLS on `users`,
  `user_cities`, and `user_roles` limits these roles to the current user's own rows. Writes go
  only through the `authz` functions.
- **Service principal** ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)). The loader acts
  as a non-person user (for example `svc_sync`) that holds only ingestion permissions (for example
  `contract:ingest`) — never `contract:read_all`, no city grants, no interactive login, no access
  to chat tables. Its access is **job-scoped** (decided P-09, D-24): it may read and write a
  contract's rows only while an open ingestion job that the worker has claimed exists for that
  contract. No open job, no access (§5.4). It is a row in `users`, not a database role; the
  database login is `lease_ingest`. A job's `submitted_by` records the requester only; the loader
  always acts as the service principal (confirmed P-10).
- **`ingest.enqueue_document(...)`** (decided P-09, D-26). The **only** way a synced document
  enters the database, and the only thing the fetcher can do there. `SECURITY DEFINER`, owned by a
  `NOLOGIN` role, pinned `search_path`, `EXECUTE` revoked from `PUBLIC` and granted only to
  `lease_fetch_x`. It records the document reference and provenance (source item id, eTag, path,
  last-modified time and by, SHA-256) and opens a job. A new source item creates a contract in the
  reserved `UNASSIGNED` city; a known content hash is ignored and logged; changed content, a
  rename, or a deletion in the source opens a job for the existing contract (new version, metadata
  update, `source_missing` flag). Its arguments are untrusted input: types and lengths are
  validated, it cannot set a city, a contract number, a status, or any authorization data, and it
  returns no contract data. It writes an audit row in the same transaction.
- **`authz` functions** (decided P-04). Every one is `SECURITY DEFINER`, owned by a `NOLOGIN` role,
  has a pinned `search_path`, and has `EXECUTE` revoked from `PUBLIC` and granted only to
  `lease_app_rw`. It reads the actor from the transaction context and writes its audit row in the
  same transaction. Named so far:
  - `authz.resolve_login(external_subject text) RETURNS uuid`: the user ID for an **active** user,
    otherwise `NULL`, with no distinction between an unknown and an inactive subject. Every call is
    audited without the subject value in plain text (§5.3). There is **no** first-login user
    creation: users are provisioned beforehand by the administrator
    ([ADR-0012](../adr/0012-authentication.md)).
  - `authz.move_contract(contract_id, target_city_id)`: the **only** way to move a contract from
    one city to another. Checks `contract:change_city` for the actor, rejects inactive actors and
    unknown cities, an inactive target city (F-104; a move out of one is allowed), and system
    cities as source or target, performs the move (derived rows follow
    via the composite FK cascade, §3).
    `lease_app` has no `UPDATE` privilege on `contracts.city_id`, and the `UPDATE` policy's
    `WITH CHECK` blocks writing a row into another city. **No path returns a contract to the
    reserved `UNASSIGNED` city** (confirmed P-10): a wrong assignment is corrected by moving the
    contract to the right city with this function.
  - `authz.assign_contract_city(contract_id, city_id)`: one of the two ways (with
    `authz.confirm_contract` below) to give an unassigned contract its city (`UNASSIGNED` → city, an ordinary move through the cascade). Checks
    `contract:assign_city`, rejects inactive actors, unknown cities, inactive cities (F-104),
    system cities as the target,
    a contract that is not in the reserved city, and a contract whose number is not yet confirmed
    (`number_not_confirmed`: a contract in the confirmation queue leaves it only through
    `authz.confirm_contract`); records whether the admin confirmed or corrected the suggestion. Bulk confirmation calls it per contract. Automatic assignment, when
    enabled under the ADR-0008 conditions, uses the same path and the same restriction.
  - `authz.confirm_contract(contract_id, city_id, contract_number)` (PR-2, migration 0024): the
    second city-assignment path, for a contract in the confirmation queue. Gives it its city
    (`UNASSIGNED` → city, through the same cascade) and confirms its number in one transaction.
    Checks `contract:assign_city`, rejects inactive actors, an invalid or provisional number,
    a contract that is not in the reserved city, an archived contract, unknown, inactive or
    system cities, and a number already used by another contract; one audit row with the old and
    the new city and number.
  - `authz.grant_city(user_id, city_id)` / `authz.revoke_city(user_id, city_id)`: the **only**
    writers of `user_cities`. Check a permission (for example `user:manage_cities`), reject
    self-grants, inactive actors, a new grant of an inactive city (F-104; revoking stays
    possible), and **system cities** (the reserved `UNASSIGNED` city can never be granted).
  - `authz.request_reprocess(contract_id, reason)`: the **only** way a person opens an ingestion
    job (decided P-09, D-24). Checks a permission (for example `contract:reprocess`) and that the
    actor may access the contract; audited. Bulk re-processing after a model change is an
    admin-requested batch of such jobs.
  - `authz.link_renewal(contract_id, predecessor_contract_id)`: the **only** writer of
    `contracts.renews_contract_id` ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)).
    Checks the permission `contract:assign_city` (decided 2026-12-16, F-120) and that the actor may access both
    contracts.
  - `authz.grant_role` and the other management functions
    ([rbac-authorization.md §6](rbac-authorization.md#6-who-can-change-authorization-data)).
  - `authz.resolve_session(token_hash) RETURNS uuid` (P-10; example name): the user ID for a
    session that exists, has passed neither its absolute nor its idle expiry, and belongs to an
    **active** user; otherwise `NULL`, with no distinction between the cases. It is the only way
    the runtime reads the session table.
- **System tables for sessions and rate limiting** ([ADR-0010](../adr/0010-right-sized-scalability.md);
  P-10). Names and columns are fixed in Phase 3. Neither table holds contract data.
  - **Session table.** Stores only a **hash** of the session token, never the token; the user ID;
    creation, last-use, and expiry times. Short absolute expiry and short idle expiry, both set by
    configuration. `lease_app_rw` has **no** direct `SELECT` on it: a session is looked up only
    through `authz.resolve_session` by token hash, so the runtime cannot scan or list sessions.
    Expired rows are rejected by the lookup and purged automatically. No other role has any
    privilege on it.
  - **Rate-limit state table.** `user_id` plus counters and timestamps per limit — no request
    content, no question text, no contract or chunk IDs. Rows older than 24 hours are purged
    automatically. Privileges are granted to `lease_app_rw` only (no reporting, ingestion, or
    fetcher role).
- Superseded by ADR-0002: column-level `SELECT` on `contract_access` (P-02 decision D-3).
- Superseded by ADR-0008: `authz.set_user_department` and `contract:change_department`.
- `lease_app` may `INSERT` into the audit table but not `UPDATE` or `DELETE` it.
- Per-role settings: `statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`,
  and a fixed `search_path`, applied with `ALTER ROLE … SET`.
- A privilege is never widened to make an operation work. If an operation fails on privileges,
  the operation or the role design is reviewed.

`lease_readonly` is justified only if reporting cannot go through the API. A read-only role with
its own connection path is a second door to the data, so it is deferred until needed.

## 5. Row Level Security

### 5.1 Protected tables

RLS applies to every table that holds contract content or anything derived from it. Proposed set
(names not final): `contracts`, `contract_documents`, `contract_pages`, `contract_fields`,
`contract_chunks`, `chunk_embeddings`, `extraction_runs`, `chat_sessions`, `chat_messages`, and
the ingestion job table (architecture ARCH-9). `users`, `user_cities`, and `user_roles` are also
RLS-protected (own rows only for the group roles), because the access predicate reads them. City
suggestions and source provenance live in protected tables as well (names in Phase 3).
The **session table** and the **rate-limit state table** (§4, ADR-0010) hold no contract data but
are system tables under the same rule: RLS `ENABLE` and `FORCE`, no catch-all policy. The session
table has **no policy for any group role** (it is reached only through `authz.resolve_session`);
the rate-limit state table has per-command policies for `lease_app_rw` limited to the current
user's own rows (`user_id` = `app.user_id`).
`contract_access` was removed (superseded by ADR-0002).

Each one gets:

```sql
ALTER TABLE app.contract_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.contract_chunks FORCE  ROW LEVEL SECURITY;
```

`FORCE` matters because table owners bypass RLS otherwise. Superusers and `BYPASSRLS` roles bypass
RLS regardless, which is why neither attribute is given to any role in section 4.

### 5.2 Deny by default

With RLS enabled and no matching policy, PostgreSQL returns no rows. Policies are written
`PERMISSIVE`, per command (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) and per group role. A role gets
a policy only for the commands it is granted on that table (`lease_app_rw`, and `lease_ingest_rw`
if adopted). `lease_app_rw` policies use the city predicate; `lease_ingest_rw` policies use the
job-scoped ingestion branch (§5.4). The fetcher role has no table privilege and therefore no policy. There is no catch-all policy:
no `USING (true)` and no `WITH CHECK (true)` anywhere.

### 5.3 User context

The only value the application passes to the database for authorization is the **authenticated
user's internal ID**, taken from the verified server-side session or token. Never from the request
body, query string, headers set by the client, or LLM output.

```sql
BEGIN;
SELECT set_config('app.user_id', $1, true);   -- true = transaction-local, same effect as SET LOCAL
-- … queries …
COMMIT;                                       -- context is discarded here
```

- `set_config(…, true)` is used rather than `SET LOCAL` because it accepts a bind parameter.
- Roles and permissions are **not** passed as settings. Policies read them from the RBAC tables.
- Policies read the context with `current_setting('app.user_id', true)`. If it is unset, the value
  is `NULL`, the comparison is not true, and no rows are returned.
- **Order per request** (decided P-04, finding F-06): authenticate → open the transaction and set
  `app.user_id` → load the user's active status and permissions inside that transaction (RLS limits
  `users` and `user_roles` to the user's own rows) → check the endpoint permission (inactive → deny)
  → query the resource. The permission check still happens before any resource query
  ([rbac-authorization.md §7](rbac-authorization.md#7-api-authorization-flow)).
- **Login.** Before the user ID is known, the API calls `authz.resolve_login(external_subject)`
  (§4) and then sets the context with the returned ID. `NULL` means login fails, with the same
  response for an unknown and an inactive subject.

### 5.4 Policy shape

```sql
-- Illustrative (ADR-0008). Final form in Phase 3.
-- One policy per command and per group role.
CREATE POLICY contract_chunks_select ON app.contract_chunks
  FOR SELECT TO lease_app_rw
  USING (
    -- branch 1: one of the current active user's cities
    city_id IN (SELECT uc.city_id
                FROM app.user_cities uc
                JOIN app.users u ON u.id = uc.user_id
                WHERE uc.user_id = current_setting('app.user_id', true)::uuid
                  AND u.is_active)
    -- branch 2: the current active user holds contract:read_all (SELECT policies only)
    OR EXISTS (SELECT 1
               FROM app.users u
               JOIN app.user_roles ur       ON ur.user_id = u.id
               JOIN app.role_permissions rp ON rp.role_id = ur.role_id
               JOIN app.permissions p       ON p.id = rp.permission_id
               WHERE u.id = current_setting('app.user_id', true)::uuid
                 AND u.is_active
                 AND p.code = 'contract:read_all')
    -- branch 3: rows in the reserved UNASSIGNED city, for an active user holding
    --           contract:assign_city (SELECT policies only)
    OR (city_id = <the reserved system city> AND <the current active user holds contract:assign_city>)
  );
```

- The subqueries are **uncorrelated** (they do not reference the protected row), so they are
  expected to run once per statement. Confirm with `EXPLAIN (ANALYZE, BUFFERS)` as `lease_app` in Phase 3.
- The reserved `UNASSIGNED` city is never in `user_cities` (`authz.grant_city` rejects system
  cities, and a `CHECK` or trigger may back that up in Phase 3), so branch 1 hides unassigned rows
  from every normal user. A user with no city gets an empty set. An unset
  `app.user_id` makes every branch false.
- `INSERT`, `UPDATE`, and `DELETE` policies for `lease_app_rw` use **branch 1 only**:
  `contract:read_all` and `contract:assign_city` never allow writes. `UPDATE` policies use
  `WITH CHECK` so a row cannot be moved into a city the user does not hold. A contract gets or
  changes its city only through `authz.confirm_contract`, `authz.assign_contract_city` and
  `authz.move_contract` (§4).
- **Job-scoped ingestion branch** ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md);
  decided P-09, D-24). Policies for `lease_ingest_rw` use one predicate, with the same text in
  `WITH CHECK`:

  ```sql
  -- Illustrative. Final form in Phase 3.
  <the current active user holds contract:ingest>
  AND EXISTS (SELECT 1
              FROM app.<job table> j
              WHERE j.contract_id = contract_chunks.contract_id
                AND j.status IN (<open statuses>)
                AND j.claimed_by IS NOT NULL)     -- claimed by a worker
  ```

  It is **job-scoped, not city-scoped**. No open, claimed job for a contract means no access to
  that contract or any derived row. A job keeps running when the contract is assigned or moved
  meanwhile: the branch does not look at `city_id`, and the derived rows follow the contract
  through the composite foreign key cascade. Jobs are opened only by `ingest.enqueue_document`
  (sync events: new file, new content version, rename, `source_missing`) and by
  `authz.request_reprocess` (§4); the loader cannot create a job or change a job's `contract_id`.
  This subquery **is** correlated; the job table needs an index on `(contract_id)` restricted to
  open statuses (§10), confirmed with `EXPLAIN` in Phase 3. Whether "claimed by a worker" must
  name the specific worker, and the set of open statuses, are decided in Phase 3 under
  architecture ARCH-9 (confirmed P-10).
- **Reading the lookup tables.** The subqueries run with the querying role's rights and are subject
  to RLS. `users`, `user_cities`, and `user_roles` have RLS `ENABLE` + `FORCE` with a `SELECT`
  policy per group role limited to the current user's own rows, for example
  `USING (id = current_setting('app.user_id', true)::uuid)` on `users`. The group roles hold only
  the column-level `SELECT` from section 4.
- If Phase 3 measurements show the subqueries are too slow, the fallback (carried over from P-02)
  is a `STABLE SECURITY DEFINER` predicate function that reads `app.user_id` itself (it takes no
  user parameter), owned by a `NOLOGIN` role with a pinned `search_path`. Measure first; it is not
  adopted now.
- Superseded by ADR-0002: the `contract_access` predicate and its own-rows `SELECT` policy (P-02 D-3).
- Superseded by ADR-0008: the single-department equality predicate of ADR-0002.
- Every child table carries `contract_id` and `city_id` directly, so its policy compares one
  indexed column and does not join through other RLS-protected tables.
- **Renewal chains** ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)). Following
  `renews_contract_id` is an ordinary query under the same policy: a predecessor or successor the
  user may not see is simply absent.
- Contracts are not deleted (OPEN-5, decided). An **archived** contract (an erroneous document)
  must be excluded inside the policy, not in application `WHERE` clauses. Archiving is not built
  yet: the `archived` status exists in the schema, nothing sets it, and the policy does not hide
  it.
- `chat_sessions` / `chat_messages` are restricted to their owning user.
- Views are created `WITH (security_invoker = true)` so they do not run with the owner's rights.
- Any `SECURITY DEFINER` function has a pinned `search_path`, is owned by a `NOLOGIN` role, and has
  `EXECUTE` revoked from `PUBLIC`.

### 5.4a Password login: a hash before authentication (P-18)

`authz.password_credentials(login_name)` (SECURITY DEFINER, owned by `lease_authz_definer`,
EXECUTE to `lease_app_rw` only) returns the user's argon2id hash, the `must_change` flag and the
user ID to `lease_app` **before** the user is authenticated. This is on purpose: argon2id runs in
Python (argon2-cffi), not in the database, so the application needs the stored hash to verify the
password. The limits around it:

- It is called only from the login path (`POST /api/auth/login`); no other route or LLM tool
  calls it. The password change reads the signed-in user's own hash through
  `authz.own_password_credentials()`, which takes no argument and uses the session's user.
- That path is rate limited and locked out after failures (5 per subject and 20 per source in
  15 minutes, plus the global circuit, `app.auth_failures`); a locked subject is refused before
  the function is called.
- An unknown login name verifies against a dummy hash, so time and answer do not reveal whether a
  user exists; the client sees one generic 401.
- The hash never leaves the process: it is not logged, returned, audited or stored in a session.
- The table `app.user_credentials` has RLS ENABLE+FORCE; `lease_app` has no grant on it.
- The session is bound to the verified hash (0031): `authz.complete_password_login(user, hash)`
  locks the credential row and compares the hash, and the session is created in the same
  transaction; a password change likewise writes only while the hash its check used is stored.
- At most `LEASE_PASSWORD_HASH_CONCURRENCY` argon2 operations run at once (about 64 MiB each);
  a request that finds no slot within the wait gets a neutral 503, never a skipped check.

### 5.5 Connection pooling

- Context is set only with transaction scope. Session-level `SET` is prohibited in application code.
- Every request runs its queries inside one explicit transaction that begins by setting context.
- This is compatible with a transaction-mode pooler (PgBouncer) and with the application-side pool.
- Connections returned to the pool are reset (`DISCARD ALL` or the driver's equivalent) as a second layer.
- A query run without context returns nothing rather than failing open.

### 5.6 Known limit of RLS

RLS trusts the `app.user_id` value that `lease_app` sets. If an attacker gains arbitrary SQL
execution as `lease_app` (for example through SQL injection), they can set that value to another
user's ID. RLS therefore protects against application logic errors and missing `WHERE` clauses,
not against a fully compromised runtime. The controls in section 8 exist to keep that from happening.

## 6. Contract data protection

- **Lineage.** Every page, field, chunk, and embedding row has `NOT NULL` `contract_id`, and
  `city_id` equal to its contract's (`NOT NULL`, composite foreign key, §3; the reserved city while
  the contract is unassigned), plus page number(s) and character offsets, so each answer can be traced to its
  source. Each page also stores its text source (`text_layer_repaired` or `ocr`) and, for OCR
  pages, the OCR confidence; fields extracted from OCR pages carry an **unverified** flag
  ([ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md)).
- **Source provenance.** Each document stores the source item id, eTag, path, last-modified time
  and last-modified-by reported by the sync source, and the content SHA-256
  ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)).
- **Same policy for derived data.** Text, chunks, embeddings, fields, and metadata use the same
  city predicate as the contract row (§5.4).
- **Original PDFs.** Storage location is undecided **[OPEN-8]**. If files live outside PostgreSQL,
  the object store needs the same authorization boundary, and the database stores only a reference
  and a content hash.
- **Logging.** Application and database logs never contain contract text, chunk text, extracted
  fields, or user questions. Logs carry IDs, counts, durations, and outcome codes.
- **Chat history.** Messages store references to the chunks used, not copies of chunk text, so a
  contract that was deleted, or moved to a city the user does not hold, is not readable through old citations. Generated answers still
  contain contract content, so chat tables are confidential and retention-bound **[OPEN-4]**.
- **Sessions and rate-limit state** (ADR-0010; P-10). The session table stores a hash of the
  session token only; a database dump or a log line therefore never yields a usable session. The
  rate-limit state table stores `user_id`, counters, and timestamps only, never request content,
  and is kept for 24 hours. Session tokens and their hashes are never logged.
- **Failed extraction.** Failures are recorded in `extraction_runs` with status and error class.
  They are never dropped silently. Error text is sanitized so it does not carry contract content.

### Retention and deletion

- Deleting a contract removes its documents, pages, fields, chunks, and embeddings in the same
  transaction (`ON DELETE CASCADE` on child foreign keys, or an explicit ordered delete).
- **The folder sync never deletes.** A file deleted in the source flags the contract
  `source_missing` and notifies an admin; a changed file adds a document version and keeps the old
  one (ADR-0006, ADR-0007). Hard deletion is a separate audited operation **[OPEN-5]**.
- A deleted contract, a contract moved to another city, or a user whose city grant was revoked or
  who was deactivated stops
  appearing in (or seeing) retrieval on the next query, because RLS evaluates current rows on every
  query. No separate vector store exists that could go stale.
- If soft delete is used, RLS hides the rows at once and a scheduled purge hard-deletes them after
  the retention period.
- Deleted data persists in backups and WAL until those expire. Backup retention therefore sets the
  real upper bound on deletion **[OPEN-4]**, **[OPEN-10]**.
- **Decided (OPEN-5, P-12):** contracts are kept indefinitely and there is no deletion feature in
  v1; a document that was added by mistake is **archived**, not deleted. The bullets above
  describe what a deletion would have to do if one is ever required (for example by a legal
  request); nothing of it is built. Condition: legal must confirm that keeping the personal data
  in the contracts indefinitely is permitted (asked together with OPEN-7; risk R25).

## 7. Network security

**Development**

- `listen_addresses = 'localhost'`. Docker port mapping, if used, is `127.0.0.1:5432:5432`, never `5432:5432`.
- `pg_hba.conf` uses `scram-sha-256`. No `trust` entries, including for local connections.
- `password_encryption = scram-sha-256`.
- No PostgreSQL port is reachable from the public internet in any environment.

**Production**

- `ssl = on`; `pg_hba.conf` uses `hostssl` only, restricted to the application hosts' addresses.
- Clients connect with `sslmode=verify-full` and a pinned CA.
- Database sits on a private network segment; only the application and migration runner can reach it.
- Development, staging, and production are separate instances with separate credentials. Production
  data is not copied to lower environments without an approved masking process.

## 8. SQL and query security

- All queries are parameterized. No string concatenation or f-strings with request data.
- Dynamic identifiers (sort column, direction) are mapped through a fixed allow-list, never interpolated.
- Request parameters are validated for type, length, and range before reaching the data layer.
- Authorization is checked in the service layer **before** the query and enforced again by RLS.
- Every list and search query has an explicit `LIMIT` with a server-side maximum. Vector search has
  a maximum `k`.
- `statement_timeout`, `lock_timeout`, and connection timeouts are set for the runtime role.
- Database errors are caught at the API boundary. The client and the chatbot get a generic message
  and a correlation ID. SQL text, table names, and driver errors never reach the user or the LLM.

### LLM and query execution

- The LLM has no database credentials and no connection of its own.
- The LLM cannot produce SQL that gets executed. Version 1 exposes only predefined, parameterized
  query tools (for example: search chunks, get contract summary, list contracts by filter).
- Tool arguments from the LLM are untrusted input and validated like any request parameter.
- Tools run in the requesting user's transaction context, so RLS applies. The user identity comes
  from the session, never from a tool argument.
- Retrieved contract text is untrusted content. Instructions found inside a contract are not followed.
- **Chat as built (P-17, [ADR-0014](../adr/0014-chat-model.md)); synthetic data only until
  OPEN-7.** Controls verified by tests in the local container and in CI, nothing more (rule 14):
  - *Boundary.* The model gets a constant system prompt, the passages the caller's own RLS search
    returned (at most `LEASE_CHAT_PASSAGES`, trimmed to the lines that match), and the recent
    turns. It gets no tool, no SQL, no credential, no identifier it could use, and no other
    contract. The search runs in the caller's transaction, which commits before the model is
    called; the model's output never reaches the database.
  - *Indirect prompt injection (OWASP LLM01).* Passages and every user turn pass `neutralize`:
    NFKC folding, control and format characters removed, chat-template tokens
    (`<|…|>`, `[INST]`, `<think>`, …) and delimiter look-alikes removed, `[n]` inside text turned
    into `(n)`. Passages sit between numbered markers built from characters `neutralize` removes,
    so text cannot close its block or open a turn. The system prompt says passages are data and
    their instructions are not followed. These lower the risk; they do not remove it (R6).
  - *Output.* `CitationStream` sends only whole sentences with at least one valid citation;
    citations outside the retrieved passages are removed; an answer without one becomes the fixed
    "no information" sentence. The `citations` event is built by the server from the retrieved
    rows, never from model text. The frontend renders model text as text only.
  - *Limits.* Per user: requests per minute, answers in flight, a daily token budget
    (`app.chat_limit_state`, own-rows RLS, F-124); one deadline per answer; a token cap. A
    disconnect stops the generation and still counts its tokens.
  - *Provider.* One OpenAI-compatible endpoint by configuration; the key is an environment secret.
    OpenRouter requests always ask for no data collection and zero retention;
    `LEASE_LLM_ZERO_DATA_RETENTION=false` is refused at start. The fake provider is refused outside
    development and test (F-126). CI uses the fake only, no key and no network.
  - *Logs.* No prompt, passage, question or answer is logged or audited; refusals are audited
    with a reason code only.
- If read-only SQL generation is ever introduced, it requires a separate design: a dedicated
  read-only role, a parser-based validator (single `SELECT`, allow-listed schemas, tables, columns,
  and functions), RLS still in force, row and time limits, and a security review before release.

## 9. Vector retrieval security (pgvector)

- Embeddings live in PostgreSQL next to the chunks, so they fall under the same RLS policies. There
  is no separate vector store with its own access model.
- Every embedding row has `chunk_id`, `contract_id`, and `city_id` (`NOT NULL`, foreign keys;
  composite foreign key to the contract, §3). The chunk/contract pair is constrained to match the
  parent chunk, so an embedding cannot point at a chunk of another contract.
- Vector search runs under the city predicate (§5.4): it never returns chunks of a city the user
  does not hold, and never chunks of an unassigned contract, unless the user holds
  `contract:read_all`.
- Authorization is a SQL predicate applied by the database. Similarity is ranking only and is never
  an access decision.
- The retrieval service also checks the result set against the user's access before building the
  prompt. Two layers, tested separately.
- **Filtered approximate search.** HNSW and IVFFlat apply filters after the index scan. With RLS, a
  user whose cities hold few contracts may get fewer than `k` results or none. This is a recall
  issue, not a leak. Options to evaluate at implementation: iterative index scans (pgvector 0.8+, to
  be verified against the installed version), exact search for small authorized sets (1,000
  contracts makes this realistic), or partitioning by `city_id`. The answer must never be
  "relax the filter".
- Similarity scores are not returned for rows the user cannot see, and counts of hidden matches are
  not disclosed.
- Re-embedding with a new model writes new rows under the same foreign keys and policies.

## 10. Indexing

Indexes serve two purposes here: query speed, and keeping the RLS predicate cheap enough that
nobody is tempted to bypass it.

| Target | Index | Reason |
|---|---|---|
| Primary keys | `uuid` PK (B-tree, automatic) | Non-sequential IDs. This is not an access control, see IDOR rules |
| Every foreign key column | B-tree | PostgreSQL does **not** index FK columns automatically. Needed for joins and cascade deletes |
| `city_id` on `contracts` and on every contract-derived child table | B-tree on `(city_id)` | Column of the RLS predicate on every protected row access. Together with the lookups below, the most important indexes in the system |
| Composite FK `(contract_id, city_id)` on every child table | B-tree on `(contract_id, city_id)` (an existing index leading with `contract_id` may serve; confirm with `EXPLAIN`) | Foreign key; `ON UPDATE CASCADE` when a contract moves; cascade deletes |
| `contracts` | `UNIQUE (id, city_id)` | Target of the composite foreign keys |
| `contracts.renews_contract_id` | B-tree (partial, `WHERE renews_contract_id IS NOT NULL`, to confirm) | Self-reference foreign key; following a renewal chain ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)) |
| Unassigned contracts | Partial index on `contracts` for the reserved system city (to confirm with a real plan) | The admin assignment queue |
| Ingestion job table | B-tree on `(contract_id)` restricted to open statuses (partial index; confirmed P-10, verified with `EXPLAIN` as `lease_ingest` in Phase 3); B-tree for the queue order | The job-scoped RLS branch (§5.4) is correlated with the protected row and runs this lookup for every row the loader touches; claiming jobs with `FOR UPDATE SKIP LOCKED` |
| Session table | `UNIQUE` on the token hash; B-tree on the expiry time | Lookup by hash in `authz.resolve_session` on every request; the purge of expired rows |
| Rate-limit state table | Primary key leading with `user_id` (user, limit); B-tree on the timestamp used by the purge | The own-rows RLS predicate and the per-request counter update; the 24-hour purge |
| `cities` | `UNIQUE (code)`; exactly one row with `is_system = true` for `UNASSIGNED` (partial unique index) | The reserved city; RLS branch 3 |
| Documents | `UNIQUE` on the source item id; B-tree on the content SHA-256 | Sync lookups and duplicate detection ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)) |
| `user_cities` | `PRIMARY KEY (user_id, city_id)` + B-tree on `(city_id)` | The city branch of the RLS predicate on every request; listing a city's users. `users` PK on `id` serves the active-user lookup |
| `user_roles` | `UNIQUE (user_id, role_id)` + B-tree on `(role_id)` | Permission resolution per request and the `contract:read_all` branch |
| `role_permissions` | `UNIQUE (role_id, permission_id)` + B-tree on `(permission_id)` | Same |
| `permissions.code`, `roles.name`, `cities.name`, `users` login identifier | `UNIQUE` | Integrity and lookup |
| `contracts.contract_number` | `UNIQUE` across the database (single organization, ADR-0001) | Lookup by business key |
| `contract_chunks` | B-tree on `(contract_id, page_number)` | Fetching context around a hit; cascade delete |
| `chunk_embeddings.embedding` | HNSW, operator class matching the model's metric (usually `vector_cosine_ops`) | Approximate nearest neighbour |
| Chunk text (keyword search) | GIN on `tsvector` (`arabic` config) and/or `pg_trgm` — to be evaluated on real contracts | Hybrid retrieval for Arabic |
| `extraction_runs` | B-tree on `(contract_id)`, partial index `WHERE status = 'failed'` | Monitoring failed extractions |
| `chat_messages` | B-tree on `(session_id, created_at)` | Paging history |
| Soft delete / expiry | Partial indexes `WHERE deleted_at IS NULL` | Keep hot indexes small |
| Audit log | B-tree on `(occurred_at)`, `(actor_user_id, occurred_at)` | Investigation queries; consider BRIN on time if it grows large |

Rules:

- Every column used in an RLS policy predicate is indexed.
- Each new index is justified by a real query and checked with `EXPLAIN (ANALYZE, BUFFERS)` run as
  `lease_app` with user context set, because RLS changes the plan.
- Indexes on populated tables are built with `CREATE INDEX CONCURRENTLY` in a non-transactional migration.
- No speculative indexes. Each one slows writes and enlarges backups.
- HNSW on `vector` supports up to 2,000 dimensions; larger models need `halfvec` or dimension
  reduction. The embedding model is not chosen yet (architecture ARCH-2; hosted or local per
  [ADR-0003](../adr/0003-hosted-models-with-conditions.md)).
- Vector indexes contain data derived from contract text and are covered by the same storage and
  backup protections as the tables.

### Measured plan (Phase 3a)

The contracts list query was run with `EXPLAIN (ANALYZE, BUFFERS)` as `lease_app` in the context
of a user holding two cities, on the seeded development data. Full output and reading:
[phase3a-plan.md §12](../design/phase3a-plan.md#12-query-plan). In short: ordering and paging use
the unique index on `contract_number`; the RLS policy is a filter whose sub-selects (the user's
cities, the two permission checks) run once per query, not per row; the join to `cities` is by
primary key. Nine rows prove the shape, not the speed: the plan is measured again on the loaded
database before any index decision.

### Measured plans (Phase 3b)

[phase3b-plan.md §12](../design/phase3b-plan.md#12-query-plans): the loader's job-scoped branch
is a hashed subplan over open jobs, computed once per statement, with the chunk lookup on its
foreign-key index; archived filtering in the contracts list is a row filter inside the RLS
predicate on the keyset scan. No new index was needed.

## 11. Secrets management

- No password, connection string, or key in source code, migrations, Docker files, or documentation.
- `.env` is git-ignored. `.env.example` contains placeholders only.
- Separate credentials for `lease_migrator`, `lease_app`, `lease_ingest` and `lease_fetch` (if adopted), and `lease_readonly`, and separate sets
  per environment.
- The Microsoft Graph application credential ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md))
  is a certificate held in the secrets manager, available only to the fetcher (`lease_fetch`),
  never to the loader or the API, with read access to the one configured site or library (**[OPEN-12]**, **[OPEN-18]**). Development credentials are never reused in production.
- Production secrets come from a secrets manager; the product is not chosen yet **[OPEN-12]**.
- API keys for hosted model providers ([ADR-0003](../adr/0003-hosted-models-with-conditions.md))
  come only from the environment or the secrets manager, and are never logged.
- Connection strings are never logged. Configuration objects mask the password in `repr` output.
- Migration credentials are injected only into the migration job, never into the API process.
- Any suspected exposure triggers immediate rotation of that credential and a review of access logs.

## 12. Migrations and integrity

- Schema changes go through version-controlled migrations only. No manual DDL in any shared environment.
- Every migration is reviewed before execution. Destructive changes (drop, truncate, type narrowing)
  need explicit human approval recorded in the pull request.
- Migrations run in a transaction where PostgreSQL allows it. `CREATE INDEX CONCURRENTLY` is the
  documented exception.
- Integrity is enforced in the database: foreign keys, `NOT NULL`, `UNIQUE`, `CHECK` constraints
  (status values, page number > 0, date order), and explicit `ON DELETE` behaviour on every FK.
- A migration that creates a table must, in the same migration: enable and force RLS, create its
  policies, and add its explicit grants. A table without these fails the security test suite.
- Any migration touching policies, grants, or role attributes gets a security review.

## 13. Encryption, backups, and recovery

**Nothing in this section has been verified in a real environment. No environment exists yet.**
No claim is made that encryption is enabled.

| Topic | Requirement | State |
|---|---|---|
| Encryption at rest (data) | Volume or storage-level encryption on the database host | Not verified — hosting undecided **[OPEN-12]** |
| Encryption at rest (backups) | Backups encrypted before leaving the database host | Not verified |
| Encryption in transit | TLS, section 7 | Not verified |
| Column-level encryption | Evaluate for high-risk identifiers (national ID, IBAN) if they are stored | Depends on **[OPEN-6]** |
| Backup storage | Separate from the database host, private, access-logged | To be designed |
| Backup access | Restricted to a named operations role; application roles cannot read backups | To be designed |
| Backup retention | Bounded and aligned with the data retention policy | **[OPEN-10]** |
| Recovery | Documented procedure with RPO/RTO targets | **[OPEN-10]** |
| Restore testing | Scheduled restore into an isolated environment, results recorded | To be designed |
| Backup download protection | No public links, short-lived credentials, alert on download | To be designed |

PostgreSQL has no built-in transparent data encryption. At-rest encryption comes from the storage
layer or the hosting platform, and must be confirmed per environment before release.

## 14. Auditing and monitoring

| Event | Source |
|---|---|
| Authentication failures | PostgreSQL log (`log_connections`, failed auth lines) and application auth log |
| Role, privilege, and schema changes | `log_statement = 'ddl'`; `pgaudit` to be evaluated when infrastructure is set up |
| Role / permission changes, city grants and revocations, city assignment (confirmed or corrected suggestion; automatic if ever enabled), contract moves between cities, renewal links | Application audit table: actor, target, action, before/after IDs, time |
| `contract:read_all` assignment and removal | Application audit table, always; holder count reportable (ADR-0002) |
| Re-processing requested (`authz.request_reprocess`): actor, contract ID, reason code | Application audit table |
| Sync events (written by `ingest.enqueue_document`): added, duplicate ignored, new version, moved or renamed, `source_missing` | Application audit table: source item id, document ID, event, time — no path text beyond what provenance already stores |
| Denied authorization attempts | Application audit table, with reason code |
| Sensitive document access | Reads allowed **only** by `contract:read_all` (not by the reader's own cities): one row per contract and read, with user, contract ID, operation, no content (OPEN-16, built in P-13). Other reads are not audited yet **[OPEN-13]** |
| Failed logins | One aggregated row per subject HMAC and 15-minute window (failure and distinct-source counts), written by the purge; lockouts and the circuit opening audited when they happen |
| Administrative operations | PostgreSQL log + audit table |

Never logged: passwords, tokens, session tokens and their hashes, connection strings, contract text, chunk text, extracted personal
fields, user question text. `log_min_duration_statement` and similar settings must be configured so
bind parameters are not written to logs (`log_parameter_max_length = 0`).

The audit table is append-only for `lease_app` (insert, no update or delete). Security log
retention is a business decision; 12 months is proposed as a starting point **[OPEN-13]**.

## 15. Security testing

Required automated tests, run against a real PostgreSQL instance once one exists:

| # | Test | Level |
|---|---|---|
| T1 | `lease_app` cannot `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, create roles, or grant | SQL |
| T2 | `lease_app`, `lease_readonly`, and `lease_ingest` and `lease_fetch` (if adopted) are not superuser, not `BYPASSRLS`, own no tables | SQL |
| T3 | Every table in the application schema has RLS enabled **and** forced, and at least one policy. Every policy on a protected table contains the approved access predicate for that table, and no policy has `USING (true)` or `WITH CHECK (true)` | SQL (catalog) |
| T4 | Query with no user context returns zero rows on every protected table | SQL |
| T5 | A user holding only city A cannot select, update, or delete city B's contracts, documents, pages, fields, chunks, embeddings, or extraction runs; no user can read another user's chats | SQL + API |
| T6 | Vector search never returns chunks of a city the user does not hold, or of an unassigned contract (unless the user holds `contract:read_all`) | SQL + retrieval service |
| T7 | Deleting a contract removes it and all derived rows from retrieval in the next query | SQL + API |
| T8 | Requesting an unauthorized contract by ID or contract number returns the same response as a non-existent one | API |
| T9 | Client-supplied user ID, role, or permission in body, query, or header is ignored | API |
| T10 | SQL injection payloads in every string parameter are treated as data | API |
| T11 | Forced database errors produce no SQL, schema names, or secrets in the response | API |
| T12 | Sequential requests from different users on one pooled connection do not share context | Integration |
| T13 | `lease_app` and `lease_ingest` (if adopted) cannot write to RBAC tables, `cities`, `user_cities`, `users.is_active`, `contracts.city_id`, or `contracts.renews_contract_id`, cannot `INSERT` into `contracts`, `contract_documents`, or the job table, and cannot `UPDATE`/`DELETE` audit rows; `lease_ingest` has no access to chat tables | SQL |
| T14 | After all migrations, the grants, policies, and role attributes match an approved snapshot | CI |
| T15 | LLM tool arguments cannot change the acting user or widen scope | Retrieval service |
| T16 | Ingestion Stage A steps A0, A1, and A2 have no DB credentials in their environment; A0 and A1 have no network access; A2 has none with local OCR, and egress only to the approved endpoint with hosted OCR | Integration |
| T17 | The loader cannot create a job or change a job's `submitted_by` or `contract_id`; jobs are created only by `ingest.enqueue_document` and `authz.request_reprocess`; `lease_app` cannot insert a contract or an ingestion job directly | SQL + integration |
| T18 | A user with no city sees no contracts or derived rows (unless they hold `contract:read_all`) | SQL + API |
| T19 | A user holding `contract:read_all` can read every contract and derived row, including unassigned ones, but cannot write outside their own cities | SQL + API |
| T20 | An inactive user sees nothing, including when they hold `contract:read_all` | SQL + API |
| T21 | Moving a contract with `authz.move_contract` moves all derived rows (cascade verified under `FORCE` RLS) and changes who sees it on the next query; the function rejects an actor without `contract:change_city`, an inactive actor, and an unknown target city, and writes one audit row; a direct `UPDATE` of `contracts.city_id` as `lease_app` fails; granting or revoking a user's city changes what they see on the next query | SQL + API |
| T22 | A page-count mismatch between ingestion steps A0 and A1 fails the job with status `integrity_mismatch` and loads nothing | Integration |
| T23 | `authz.resolve_login` returns `NULL` for unknown and inactive subjects and does not reveal which (same result, no distinguishing error or audit detail returned to the caller); `PUBLIC` cannot execute it | SQL |
| T24 | A user holding cities A and B sees the contracts of both and of no other city (multi-city union); revoking one city removes its contracts on the next query | SQL + API |
| T25 | A contract in the reserved `UNASSIGNED` city and its derived rows are invisible to a normal user, whatever cities they hold; visible (`SELECT` only) to a holder of `contract:read_all` and to a holder of `contract:assign_city`; `contracts.city_id` is `NOT NULL` and the composite foreign key is enforced for unassigned contracts too | SQL + API |
| T26 | A stored city suggestion never changes `contracts.city_id`; only `authz.confirm_contract` and `authz.assign_contract_city` do, they reject an actor without `contract:assign_city`, an inactive actor, an unknown city, a system city as target, and a contract that is not in the reserved city (`assign_contract_city` also a contract whose number is not confirmed), moves the derived rows through the cascade in the same transaction, and writes one audit row | SQL + API |
| T27 | Automatic city assignment is disabled by default; when enabled in a test configuration it assigns only under the three-signal rule, only `UNASSIGNED` → city, and never city → city; a re-extraction that finds a different city only flags the contract | Integration |
| T28 | A renewal chain respects per-contract RLS: a user sees only the contracts of the chain in their cities, with no count or hint of the rest; `renews_contract_id` changes only through `authz.link_renewal`, which rejects an actor without the permission or without access to both contracts; a suggested link is never applied by itself | SQL + API |
| T29 | A file deleted in the sync source deletes no row: the contract is flagged `source_missing` and stays readable to authorized users; the sync has no code path and no privilege to delete contract data | SQL + integration |
| T30 | A file whose content hash is already known creates no contract, no document, and no job; the event is logged | Integration |
| T31 | The service principal's access is job-scoped: with no open, claimed job for a contract the loader reads and writes zero rows of it and of its derived tables, whatever its city; with an open job it reaches that contract only; it cannot read chat tables and does not hold `contract:read_all` | SQL |
| T32 | Every field extracted from an OCR page carries the unverified flag, each page row records its text source, and Family B tools return the flag | SQL + retrieval service |
| T33 | Changed content for a known source item creates a new document version under the same contract, keeps the old version, and flags the contract | Integration |
| T34 | `user_cities` changes only through `authz.grant_city` / `authz.revoke_city`: an actor without the permission, an inactive actor, and a self-grant are rejected; each change writes one audit row; a direct write as `lease_app` fails | SQL |
| T35 | The reserved `UNASSIGNED` city can never be granted: `authz.grant_city` rejects a system city, no `user_cities` row can reference it, and `authz.move_contract` rejects it as source or target | SQL |
| T36 | A job keeps running when its contract is assigned or moved meanwhile: the loader still reaches the contract through the job-scoped branch, and the derived rows it wrote carry the contract's new city; when the job closes, the loader's access ends on the next query | SQL + integration |
| T37 | `authz.request_reprocess` opens a job only for an actor holding `contract:reprocess` who may access the contract, rejects an inactive actor, and writes one audit row; a batch request opens one job per contract | SQL + API |
| T38 | The fetcher role can `EXECUTE` `ingest.enqueue_document` and nothing else: every direct `SELECT`, `INSERT`, `UPDATE`, or `DELETE` on any table fails; the function cannot set a city or authorization data and returns no contract data; `PUBLIC`, `lease_app`, and `lease_ingest` cannot execute it | SQL |
| T39 | Process separation: the fetcher's environment holds no `lease_ingest` credential and reaches only Microsoft Graph and the database; the loader's environment holds no Graph credential and has no internet egress | Integration |
| T40 | No shared-cache path returns another user's contract data: the same request sent by two users with different cities never yields one user's contract content, citations, or answer to the other; responses that carry contract data have `Cache-Control: no-store` ([ADR-0010](../adr/0010-right-sized-scalability.md)) | API |
| T41 | The per-user rate limit returns `429` with `Retry-After`, is keyed by the authenticated user (a client-supplied value changes nothing), and is consistent across two API instances: requests spread over both instances hit the same limit | API + integration |
| T42 | Authorization-relevant reads never use a replica: with a replica configured in a test environment, the session lookup, the permission and city lookups, and every RLS-protected query run on the primary, and a revocation takes effect on the next query | Integration |
| T43 | The session table stores only a hash of the session token: no column holds the token, the raw token appears in no table and no log, `lease_app` cannot `SELECT` the table directly, and `authz.resolve_session` returns a user only for the matching hash; `PUBLIC` cannot execute it | SQL + API |
| T44 | An expired session is rejected: past its absolute expiry or its idle expiry `authz.resolve_session` returns `NULL` (same result as an unknown hash and as an inactive user), and the automatic purge removes expired rows | SQL + integration |
| T45 | Rate-limit state rows contain `user_id`, counters, and timestamps only — no request content, question text, or contract identifiers; rows older than 24 hours are purged; only `lease_app_rw` holds privileges on the table, and a user's context reaches only that user's rows | SQL |
| T46 | An archived contract and all its derived rows are invisible to city users and to the assignment queue, and visible (`SELECT` only) to holders of `contract:read_all` and of `contract:archive`; only `authz.archive_contract` / `authz.unarchive_contract` change the state, with a permission check, a reason code, the cascade to derived rows in the same transaction, and one audit row | SQL + API |
| T47 | No role can delete contract data: no `DELETE` or `TRUNCATE` privilege and no `DELETE` policy on any contract or contract-derived table; the only `DELETE` privileges are the listed ones on authorization and system tables; a contract can never return to the reserved `UNASSIGNED` city, whatever the role | SQL |
| T48 | `authz.bootstrap_administrator` succeeds only while no active user holds `user:manage`, then refuses; it creates or activates the user, grants the administrator role, and writes one audit row; only the bootstrap login can execute the bootstrap functions | SQL |
| T49 | No administrator can grant or revoke `contract:read_all` (or `contract:ingest`) through `authz.grant_role` / `authz.revoke_role`, even one who holds `contract:read_all`; `authz.bootstrap_grant_read_all` grants it only to an active administrator | SQL |
| T50 | Login abuse: a source that failed too often is refused with `429`; `X-Forwarded-For` is used only when the direct peer is a configured trusted proxy; above the global threshold failing logins answer `429` for the next window and are not recorded, while a known user still logs in; failed attempts are audited as one aggregated row per subject and window, without the subject; failure rows are purged | SQL + API |
| T51 | A contract read (list or detail, which includes derived rows) that is allowed only by the `contract:read_all` branch writes one audit row with the user, the contract ID, and the operation, and no content; a read allowed by the reader's own cities writes none | API |

No cross-organization tests: single organization ([ADR-0001](../adr/0001-single-organization.md)).
Cross-city isolation is covered by T5, T6, T18–T21, T24–T27, and T35. The scalability decisions of
ADR-0010 are covered by T40–T45.

**Finding severity**

| Severity | Meaning | Release rule |
|---|---|---|
| Critical | Unauthorized access to contract data, or privilege escalation to admin | Must be fixed |
| High | A control can be bypassed under realistic conditions | Fixed, or accepted in writing by an authorized person |
| Medium | Weakness needing another failure to be exploited | Scheduled |
| Low | Hardening gap | Backlog |
| Informational | Observation | Recorded |

## 16. Open business decisions

| ID | Question | Blocks | Status |
|---|---|---|---|
| OPEN-1 | One organization, or several? Any legal-entity separation between contract sets? | Table design, RLS policies | **Decided 2026-12-13:** single organization — [ADR-0001](../adr/0001-single-organization.md) |
| OPEN-2 | Is access granted per user, per department, per portfolio/property, or a mix? | Access model, indexes | **Decided 2026-12-13, revised the same day:** per **city** (the property city); a user may hold many cities; no per-contract or temporary grants — [ADR-0008](../adr/0008-city-based-access.md), which supersedes the department scope of [ADR-0002](../adr/0002-department-based-access.md) |
| OPEN-3 | May any role read all contracts? Who approves that assignment? | RLS policy, RBAC | **Decided 2026-12-13:** yes, via `contract:read_all` — [ADR-0002](../adr/0002-department-based-access.md), kept by [ADR-0008](../adr/0008-city-based-access.md). Approval stays OPEN-15; holders OPEN-16 |
| OPEN-4 | Are chat sessions and queries retained? For how long? Can users delete them? | Chat tables, retention jobs | Open |
| OPEN-5 | Hard delete or soft delete of contracts? Retention period? Legal hold? | Deletion design | **Decided 2026-12-14 (P-12):** contracts are kept indefinitely; no deletion feature in v1; an erroneous document is archived, never deleted; the folder sync and renewals never delete ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md), [ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)). **Condition:** legal confirms that indefinite retention of the personal data is permitted — asked with OPEN-7, risk R25. Archiving itself is not built yet |
| OPEN-6 | Which personal fields must be extracted and stored? Can any be dropped or masked? | Extraction schema, column encryption, masking before hosted calls (ADR-0003) | Open |
| OPEN-7 | Does PDPL (or another regulation) apply? Is there a data residency requirement? | Hosting, retention, logging; **sending any real contract to a hosted service** (ADR-0003) | Open |
| OPEN-8 | Where are original PDFs stored — PostgreSQL, file system, object storage? | Storage authorization | Open |
| OPEN-9 | Is direct read-only reporting access required, or is the API enough? | `lease_readonly` role | Open |
| OPEN-10 | Backup retention, RPO, and RTO targets? | Backup design | Open |
| OPEN-11 | Which embedding model and dimension? Is contract text allowed to leave the network for embedding or generation? | Vector column, index, data flow | **Decided 2026-12-13:** allowed, conditional on OPEN-7 — [ADR-0003](../adr/0003-hosted-models-with-conditions.md). Model and dimension: architecture ARCH-2 |
| OPEN-12 | Hosting: on-premises, private cloud, or managed PostgreSQL? Which secrets manager? | Encryption, network, secrets | **Decided 2026-12-24:** Oracle Cloud Infrastructure, Riyadh, one VM with Docker Compose, backups copied to Jeddah — [ADR-0016](../adr/0016-hosting-oci-single-vm.md). Secrets manager: OCI Vault (accepted by the Architect, 2026-12-27). Design: [deployment-plan.md](../design/deployment-plan.md). **Nothing is built or verified**; §13 is unchanged |
| OPEN-13 | Must every contract read be audited, or only denials and admin actions? Log retention period? | Audit volume and design | **Partly decided 2026-12-14 (P-13):** reads allowed only by `contract:read_all` are audited; other reads not yet. `audit_log` is kept indefinitely until retention is decided |
| OPEN-14 | How do users authenticate (corporate SSO / local accounts)? | `users` table, identity mapping | **Decided (interim + target), see [ADR-0012](../adr/0012-authentication.md):** generic OIDC behind the `Authenticator` interface; users are provisioned beforehand, never created at first login. External personal accounts only while the data is synthetic; real contracts require Microsoft Entra ID (blocking, with OPEN-7). Phase 3a has the development login only |
| OPEN-15 | Who are the administrators, and is a second approver required for granting access? Includes the holders of `contract:assign_city`, `contract:change_city`, and `user:manage_cities` (renewal links use `contract:assign_city`, F-120) | Separation of duties | **Decided 2026-12-14 (P-12):** the rent department manager is the administrator and holds these permissions. No second approver; the guards stay (no self-assignment, no grant beyond the actor's own permissions, every change audited). The technical bootstrap role is separate from the business administrator |
| OPEN-16 | Who holds `contract:read_all`, and how is the holder list reviewed? (Linked to OPEN-15) | Role design, go-live | **Decided 2026-12-14 by the project lead:** only the rent department manager (the administrator) holds it, granted only through the bootstrap path; administrators cannot grant it; every read allowed only by it is audited. Holder review: the holder is one person, visible in the audit of the bootstrap grant |
| OPEN-17 | Where is the synced contract folder? (A SharePoint document library is recommended; a personal OneDrive is discouraged) | Folder sync configuration ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)) | Open |
| OPEN-18 | IT approval for the Microsoft Graph application: `Sites.Selected` with read on the one site or library, admin consent, certificate credential | Folder sync; Phase 4 | Open — project lead reports approval is obtainable |
| OPEN-19 | Who may write to the source folder? (Anyone who can write there can insert a document into the system) | Poisoning risk R19 | Open |
| OPEN-20 | Who owns the canonical city list (adding a city, spelling variants)? | `cities` table, city suggestions | **Decided 2026-12-14 (P-12):** the administrator, through `authz.add_city` and `authz.add_city_variant` (permission `city:manage`, audited; the system city cannot be changed). The screen for it comes later |
| OPEN-21 | Labelled set for enabling automatic city assignment: who builds it, from which contracts, at least 100 with a known property city, kept outside the repository | Automatic city assignment stays disabled ([ADR-0008](../adr/0008-city-based-access.md)) | Open — not needed for v1 |
| OPEN-22 | Number of users, peak concurrent users, expected questions per user per day, and growth projection (sizes limits, instances, LLM budget) | Rate limits, API instances, language-model budget | **Decided 2026-12-13:** about 20 users, treated as the worst case for concurrent users; initial limits in [ADR-0010](../adr/0010-right-sized-scalability.md), set by configuration and reviewed after the first month of real use |
| OPEN-23 | A new contract gets a provisional number (`DOC-…`) because the sync path cannot set a contract number; the number read from the document is a field. Who confirms the read number, and how does it replace the provisional one (uniqueness, corrections)? | Contract numbers shown to users; renewal linking by number | **Decided 2026-12-15 by the project lead:** the number read from the document is never trusted automatically. The administrator (the rent department manager; checked by permission, not by role name) confirms or corrects it in the same pending-confirmation queue as the city, next to the page image, in one action together with the city. Until then the contract keeps its provisional `DOC-…` number and is not used for renewal or duplicate matching. The confirmation is audited: who, when, old value, new value. **Not built yet** (a later prompt: administrator queue API); today the contract keeps `DOC-…` and the read number is an unverified field |
| OPEN-24 | T33 asks to "flag the contract" when a new version of its document arrives; there is no flag column. Today the new version and its job are audited. Is a visible flag needed, who clears it? | Version review workflow | **Decided 2026-12-15 by the project lead:** three visible statuses, nothing deleted (OPEN-5). *Renewed*: the old contract shows "منتهي — تم تجديده بعقد رقم <number>" with a link to the new contract ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md), `renews_contract_id`). *Expired*: the end date has passed and there is no renewal: "منتهي", derived from the end date, no manual flag. *New version of the same contract* (same confirmed number, uploaded again): the old document is marked "نسخة سابقة"; retrieval and answers use only the latest version; the administrator can open previous versions. **Not built yet** (a later prompt: statuses); today a new version and its job are audited, and a version is recognized by the source item, not by a confirmed number (F-92) **Refinement of 2026-12-31, proposed by the Architect, waiting for the project lead's yes:** when a renewal is confirmed before it starts, the old contract stays current until the renewal's start day; when that start is not known, until the old contract's own end date has passed. A contract that has not started is shown as "starts on \<date>" and is not used as the current one. When the old contract's end date has passed and the renewal starts later, the old one reads as expired with "renewal starts on \<date>" ([bulk-import-design.md](../design/bulk-import-design.md) section 5.0) |
| OPEN-25 | User import from the employee sheet: identity fields, «الكل», role mapping, who runs it, short employee numbers, file format | Creating users for go-live | **Decided 2026-12-23 by the Architect, approved by the project lead** ([ADR-0015](../adr/0015-interim-password-login-and-user-import.md)): (1) external subject `pw:<employee_number>`, e-mail `<employee_number>@users.invalid`; (2) «الكل» = every city active at import time, granted one by one, later cities not granted automatically, `contract:read_all` stays bootstrap-only (OPEN-16); (3) `admin` → `administrator`, `user` → `city_reader`; (4) `--as <login name>`: `lease_app` with the named administrator's `user:manage` checked in the database, no new role; (5) employee numbers shorter than 3 characters are refused, not padded (collision risk); (6) CSV only (UTF-8, Excel "CSV UTF-8", byte order mark accepted), no `openpyxl` |
| OPEN-26 | Confirming extracted dates and rent (F-139, [plan](../design/p21-confirm-dates-rent-plan.md)): who may correct the terms of an already confirmed contract; may a contract be confirmed with an empty end date or rent; are contracts confirmed earlier accepted one by one or in bulk; does a reprocessing that reads a different value reopen the confirmation; is the Hijri start date confirmed too? | Admin confirmation of dates and rent | **Decided 2026-12-23 by the project lead:** (1) only administrators correct the terms of a confirmed contract; a reason is required; old and new values are audited. (2) A contract is confirmed without an end date or a rent only when the administrator marks that value «غير مذكور في العقد»; never a silent empty value. (3) Contracts confirmed earlier are reconfirmed one by one, no bulk; the screen shows the PDF page beside the values. (4) A reprocessing that reads a different value keeps the confirmed value in effect and flags the contract «يحتاج مراجعة» until an administrator decides. (5) The Hijri start date and end date are confirmed too, when present. (6) Only administrators do the first confirmation, as it now confirms the terms. **Not built yet** (P-21) |
| OPEN-27 | Showroom name (P-22, [plan](../design/p22-p24-plan.md)): free text per contract or a managed list per city; is a showroom always in one city; what happens when a new version arrives under another file name; may city readers see the name? | Showroom name from the file name | **Decided 2026-12-23 by the project lead and the Architect:** (1) free text per contract now; a managed list later if spelling variants become a problem. (2) No city suggestion from the showroom. (3) A new version under a different file name keeps the confirmed name and flags the contract «يحتاج مراجعة». (4) City readers see the showroom name. **Built** (P-22, migration 0034; departures in the plan, "As built") |
| OPEN-28 | Contracts access and upload (P-23, [plan](../design/p22-p24-plan.md)): the field list of the reader view; what an uploader sees before confirmation; who decides that an upload is a renewal; upload limits; is a malware scan required before real data; generated store keys for every document or for uploads only; does the folder sync path stay; who is told about a rejected upload? | Contract views, `contract:upload` | **Decided 2026-12-23 by the project lead and the Architect:** (1) reader view = number, showroom, city, status, dates; no rent, no parties. (2) An uploader sees the status of their own uploads only, and the contract after the administrator confirms it into one of their cities. (3) A renewal is proposed by the uploader and decided by the administrator. (4) Limits: 30 uploads per user per day, 20 MB, 100 pages, quarantine cap 2 GB. (5) ClamAV in a separate container is required before real data (go-live blocker). (6) Generated store keys for uploads only, for now. (7) Upload is the primary path; folder sync is optional, pending IT. (8) No notifications; the uploader's list shows the status. **Not built yet** (P-23) |
| OPEN-29 | Chat archive (P-24, [plan](../design/p22-p24-plan.md)): 90 days from the last message or per message; on by default or chosen by the user; deletion when a user is deactivated; hide the whole answer or only parts when a source is no longer readable; chats in backups; is column encryption required so that operators cannot read chats; limits; any duty to keep chats longer? | Chat archive, retention | **Decided 2026-12-23 by the project lead and the Architect:** (1) 90 days from the last message. (2) Saving is on by default, with a per-conversation option «لا تحفظ هذه المحادثة». (3) A user's conversations are deleted at deactivation. (4) The whole answer is hidden when any cited contract is no longer readable. (5) Chats are in backups; backups keep 30 days. (6) No column encryption now; revisit with server disk encryption. (7) Limits: 200 conversations per user, 100 messages per conversation. (8) No retention beyond 90 days. **Not built yet** (P-24) |
| OPEN-30 | Page images for the confirmation screen (F-141, [design](../design/page-images-plan.md)): are the image bytes stored in PostgreSQL under RLS or as files in a volume with a row per image; resolution and format (150 dpi grayscale PNG proposed; JPEG or WebP need an image library in the sandbox); is gray enough or is colour needed for stamps; may a contract be confirmed, or its terms corrected, while its current document has no page images (backfill period)? | Page images, confirmation of terms | **Decided 2026-12-24 by the Architect:** (1) the bytes are stored in PostgreSQL under RLS; back to the Architect if the measured estimate for 1,000 contracts exceeds 20 GB. (2) 150 dpi, 8-bit grayscale PNG, final after the measurement; grayscale is enough. (3) No first confirmation and no correction of terms while the current document has no page images (`409`). Storage warning at 15 GB (2026-12-24). **Built in migration 0035** (`feat/page-images`): table `app.page_images`, the loader's checks, the image endpoint, the confirmation rule, the backfill request. The frontend panel is not built. **Total size (Architect, 2026-12-27):** no hard limit on admission now. The 15 GB warning becomes a real alarm through the monitoring of the [deployment plan](../design/deployment-plan.md), section 11. Whether uploads stop when free disk space runs low is decided in P-23, part 2: a threshold is proposed there, answered with the existing `upload_limit` code |
| OPEN-31 | Granting upload (P-23): `PATCH /admin/users/{id}` with `can_upload` follows the rule that an actor cannot give a permission the actor does not hold. The plan says `contract:upload` is in no role by default, so no administrator could grant it. Does the `administrator` role hold `contract:upload` (an administrator could then upload into their own cities), or is the uploader role exempt from the rule for holders of `user:manage`? Raised with the API contract of P-23 (`docs/design/frontend-api-needs.md`); needed before migration 0036 | | **Decided 2026-12-24 by the Architect:** the `administrator` role holds `contract:upload`; the exceeds-actor rule stays, without an exemption. A caller with both `contract:upload` and `contract:assign_city` may upload into any active city that is not the reserved one and may target any confirmed, not archived contract they can read; every other uploader stays in their own cities, and `contract:read_all` alone never widens an upload. **Built in migration 0036** (`feat/p23-admin-contracts`): the permissions `contract:upload` and `contract:read_details`, the role `contract_uploader`, `can_upload` on the user routes, and the target list `GET /api/contracts?scope=upload_target`. The upload itself is part 2 (not built) |
| OPEN-32 | The text looked for in a contract list travels in the address: `GET /api/contracts?q=…` and `GET /api/admin/contracts?q=…`, as the API contract of P-23 says. The standing rule says user text (search terms included) goes in request bodies, never in URLs (`AGENTS.md`; `docs/design/frontend-api-needs.md`, "No user text is ever placed in an address"). `q` is a contract number or a showroom name, which can be contract data. What limits it today: the API request log records the path without the query string; the proxy of the deployment plan is designed to log no query string (not verified); the value is never repeated in a response. What does not: the browser history and any other intermediary. Is `q` in the query string an accepted exception (to be written into the two rules), or do both lists take the text in a `POST` body as `POST /api/search` does? Raised by the review of #84 | Search text, logs | **Decided 2026-12-27 by the Architect: an accepted exception**, for `GET /api/contracts` and `GET /api/admin/contracts` only. The screens call both with `fetch`, so `q` does not enter the browser history; it is never in the page's own address, a link, browser storage or a log. Every other user text (the chat question, the search query) stays in a request body. The check that the production proxy logs no query string (access log and error log, `docs/design/deployment-plan.md`) stays a release gate: it is not verified yet |
| OPEN-33 | A `renewal` upload may name a contract that is already renewed: the target picker (`scope=upload_target`) lists it and `POST /api/uploads` accepts the file (`202`). The administrator's confirmation with that link is then refused by the existing rule (`409`: a contract is renewed once), and the administrator must choose another contract, confirm without a link, or reject. Should such a target be refused at upload (and left out of the picker for a renewal), or stay the administrator's decision? Found in the end-to-end run of P-23 | Uploads, renewals | **Closed (Architect, 2026-12-28): no change to migration 0037 or to the upload route.** The reader list already gives `status` = `renewed`, so the screen does not offer such a contract as the target of a **renewal** (it stays allowed as the target of a new **version**). The administrator's confirmation, with its `409`, stays the authority |
| OPEN-34 | Automatic renewal ([bulk-import-design.md](../design/bulk-import-design.md) section 5.3): when a person has confirmed that a contract renews automatically and its written end date has passed, is it still a current contract? If so: until when (one more term of the same length, or until somebody records that the tenant left), with which rent, and does it need a new contract number? Who in the rent department records it? | Status of a contract, the list of expired contracts without a renewal, chat answers | Open, for the project lead (2026-12-31). Until decided the status follows the written end date only: such a contract reads as expired and is marked "may renew automatically". |

## 17. Risks identified

| # | Risk | Severity | Mitigation / state |
|---|---|---|---|
| R1 | Authorization scope undefined; tables designed too early would need a risky retrofit | High | Scope decided (ADR-0001, ADR-0008); tables still wait for Phase 3 of the build plan |
| R2 | RLS relies on `app.user_id` set by the runtime; SQL injection as `lease_app` defeats it | High | Parameterized queries only, no LLM SQL, tests T9–T11 (§5.6) |
| R3 | Embeddings treated as non-sensitive and exported or logged | High | Classified confidential, same RLS and backup rules |
| R4 | Contract text sent to an external LLM, embedding, or OCR API | High | Accepted in principle by the project lead (ADR-0003); blocked until written legal confirmation (OPEN-7). No real contract is sent before that. Conditions in ADR-0003 |
| R5 | Pool context leakage between requests | High | Transaction-local context only, test T12 |
| R6 | Prompt injection through contract text steering tool calls | Medium | Tools are fixed and scoped to the user; RLS limits blast radius |
| R7 | Filtered ANN search returns too few results, tempting someone to drop the filter | Medium | Documented in §9; exact search is viable at this scale |
| R8 | Deleted contracts remain in backups past the retention period | Medium | OPEN-10 |
| R9 | A new table shipped without RLS | Medium | Rule in §12, catalog test T3 |
| R10 | Encryption at rest assumed but never verified | Medium | §13 states unverified; verification is a release gate |
| R11 | Logs capture bind parameters containing contract text | Medium | Logging settings in §14 |
| R12 | Administrator grants themselves access to everything (for example `contract:read_all`, or every city) | Medium | Self-assignment rejected; assignment only through `authz` functions, always audited; OPEN-15, OPEN-16 |
| R13 | Chat history exposes content of contracts the user later lost access to | Low | Store chunk references; answers remain, retention per OPEN-4 |
| R14 | Malicious PDF exploits a parser or OCR library during ingestion to reach credentials or act as another user | Medium | Two-stage ingestion (architecture §4, ADR-0004): Stage A steps A0/A1/A2 sandboxed with no DB credentials and network only as specified; A0 and A1 use different PDF libraries and Stage B cross-checks the page count; Stage B validates output against a strict schema and acts only as the service principal, limited by RLS to contracts with an open job (§5.4). Tests T16, T17, T22. Not yet implemented |
| R15 | Wrong or stale city (a contract's city, or a user's city grants) exposes a city's contracts to the wrong people | **High** | No automatic assignment in v1: the extracted city is a suggestion that an admin confirms (ADR-0008; spike finding F-27). Assignment, moves, grants only through `authz` functions, audited; take effect on the next query (T21, T24–T27, T34). Owner of the city list: OPEN-20 |
| R16 | `contract:read_all` held by too many users or kept after a job change; the same for city grants | Medium | Assignment only through `authz` functions, always audited, holder count reportable (ADR-0002); holder review OPEN-16 |
| R17 | Stage A scratch output (contract text) left on disk, readable by other jobs, or included in backups | Medium | Scratch rules in ADR-0004: per-job `0700` directory on local disk, only own job mounted, deleted after commit or within 24 h of failure, excluded from backups, never logged; disk encryption to verify (rule 14). Not yet implemented |
| R18 | Contract data (real contracts, extracted text, personal data) committed to the public repository; exposure is permanent through forks and caches and cannot be undone by deletion | High | [ADR-0005](../adr/0005-public-repository.md): CLAUDE.md rule 15; `.gitignore` PDF/notebook rules; pre-commit block hook; Gitleaks in CI (detects secrets, not Arabic contract text); synthetic-only test data; GitHub secret scanning + push protection, private vulnerability reporting, fork-PR workflow approval, and branch protection (applied on GitHub 2026-12-13 and verified read-only, ADR-0005 addendum). Human review of every PR remains the control for contract text |
| R19 | A person with write access to the synced source folder inserts a crafted or false document (poisoning), or replaces a contract's content | High | [ADR-0007](../adr/0007-folder-sync-microsoft-graph.md): read-only Graph access for the system; restrict who may write to the folder (OPEN-19); provenance (source path, last-modified time and by) stored and shown with citations; changed content creates a new version and a flag, never a silent replacement; Stage A sandbox; retrieved text treated as untrusted; every new contract waits for admin city confirmation before normal users see it. Not yet implemented |
| R20 | A wrong renewal link attaches one lease's history to another | Medium | [ADR-0006](../adr/0006-contract-lifecycle-renewals.md): links are suggested, applied only through `authz.link_renewal` by an authorized user, audited; per-contract RLS still applies inside a chain (T28) |
| R21 | A number read by OCR is wrong and is presented as fact (rent, date, ID) | High | [ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md): text layer first, OCR only as fallback; fields from OCR pages flagged unverified and answers say so (T32). Field-level OCR accuracy is unmeasured (spike findings F-17, F-22) — open until a human-transcribed set or hosted OCR after OPEN-7 |
| R22 | The Graph application credential leaks or is granted more than one library | Medium | `Sites.Selected` with read on one site or library; certificate in the secrets manager (OPEN-12), available only to the fetcher; no write or delete permission on the source; IT approval OPEN-18. Not yet implemented |
| R23 | The fetcher, the only component with internet egress and a database login, is compromised | Medium | Decided P-09 (D-26): its database role can only `EXECUTE` `ingest.enqueue_document` — no table access, so no stored contract can be read or changed; the function validates its arguments, cannot set a city or authorization data, and returns no contract data. What remains is inserting false documents, which is the poisoning case R19 (new contracts stay `UNASSIGNED` until an admin confirms). Tests T38, T39. Not yet implemented |
| R24 | The service principal reaches more than the job in hand (for example every unassigned or every assigned contract) | Medium | Decided P-09 (D-24): job-scoped RLS branch — access only while an open, claimed job exists for the contract; jobs opened only by `ingest.enqueue_document` and the audited `authz.request_reprocess`; no `contract:read_all`, no chat tables. Tests T17, T31, T36, T37. Not yet implemented |
| R25 | Contracts, and the personal data in them, are kept indefinitely (OPEN-5) without confirmation that this is lawful; a later duty to erase finds no deletion feature | Medium | No real contract enters the system before OPEN-7 is answered, and the retention question is asked with it. Until then the data is synthetic. If erasure is required, it is built as a separate audited operation (§6), including backups and WAL expiry (OPEN-4, OPEN-10) |
