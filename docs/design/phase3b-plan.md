# Phase 3b plan — derived tables, ingestion jobs, archiving, maintenance worker, first administrator, login abuse limits

| | |
|---|---|
| Status | Plan for prompt P-13. The implementation follows this document; a change to the plan is made here in the same commit as the code change |
| Scope | **Development environment only.** Nothing here is a claim about production (CLAUDE.md rule 14) |
| Builds on | [phase3a-plan.md](phase3a-plan.md) (P-12, merged as PR #10). Section numbers of that plan are written "3a §n" |
| Sources | [database-security.md](../security/database-security.md) §4–§6, §10, §15; [rbac-authorization.md](../security/rbac-authorization.md); [ADR-0007](../adr/0007-folder-sync-microsoft-graph.md), [ADR-0008](../adr/0008-city-based-access.md), [ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md), [ADR-0010](../adr/0010-right-sized-scalability.md), [ADR-0012](../adr/0012-authentication.md); Architect decisions on F-50 to F-62; P-13 addendum (OPEN-16) |

## 1. Decisions applied and development assumptions

| Item | Applied as |
|---|---|
| F-50 first administrator | Login role `lease_bootstrap`, used only by a command-line tool; functions `authz.bootstrap_administrator`, `authz.bootstrap_grant_read_all`, `authz.bootstrap_revoke_read_all` (section 8.3) |
| OPEN-16 (decided by the project lead, 2026-12-14) | Only the administrator holds `contract:read_all`. It is granted and revoked only through the bootstrap functions; `authz.grant_role` / `revoke_role` refuse every role that carries it (`rejected:reserved_role`). A read allowed **only** by the `read_all` branch writes an audit row (section 9.3) |
| F-51 login abuse | Per-source limit, trusted-proxy rule for `X-Forwarded-For`, global circuit, aggregated failure audit (section 8.5, 9.2) |
| F-52 | ADR-0010 addendum: general API limit 120 requests per minute per user, fixed window; chat 10 per minute when chat exists |
| F-53 / OPEN-5 archiving | `authz.archive_contract` / `authz.unarchive_contract`; archived rows hidden by RLS (section 7) |
| F-54 purge | Compose service `worker` runs `maint.purge_expired()` every 5 minutes as `lease_maint`. `audit_log` is kept indefinitely (OPEN-13) |
| F-61 / F-62 | CI: the API image is built once per run; a snapshot change prints a readable summary (section 11) |

Development assumptions (none applies to production):

| Topic | Assumption |
|---|---|
| Data | Synthetic only. The seed adds one synthetic document version, one succeeded synchronization job and extraction run, one field and one chunk per contract. Chunk and field text is made-up English ("Synthetic clause …") |
| Seed users | The development "Rent manager" holds the `administrator` role **and** `reader_all` (P-13 addendum). The separate development "Read-all reader" stays for tests; the seed writes it directly, outside the bootstrap rule |
| Bootstrap credential | `LEASE_DB_BOOTSTRAP_PASSWORD` is generated into `.env.dev` like the other passwords; in production it exists only in the operator's environment for the duration of the procedure (section 8.3) |
| Loader credential | `lease_ingest` gets a generated password in development so that the job-scoped tests can log in as the loader. It does no processing yet |
| Limits | Per-source limit 20 failures in 15 minutes; circuit 50 failures in 5 minutes. Placeholders, settings, reviewed with ADR-0010 after the first month |
| Archive reasons | Fixed codes (section 8.2), so the audit log holds no free text. To confirm with the business |
| Existing development databases | The new roles are created by the one-time bootstrap script, so a database created before P-13 must be recreated (`docker compose down -v`, delete `.env.dev`, run the README steps). Migration 0010 fails on a database whose `contract_pages` has rows (new `NOT NULL` column) |

No new dependency. No ingestion, no LLM, no embeddings: `chunk_embeddings` is deferred to Phase 5
(embedding model undecided, ARCH-2); `ingest.enqueue_document` (the fetcher's path) is built with
the folder sync in Phase 4.

## 2. Roles

New roles, created by `docker/postgres/initdb/10-bootstrap.sh` (the migrator has no
`CREATEROLE`). All `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`.

| Role | Type | Purpose | Privileges |
|---|---|---|---|
| `lease_bootstrap_x` | Group, `NOLOGIN` | Privilege set of the bootstrap tool | `CONNECT`; `USAGE` on schema `authz`; `EXECUTE` on the three bootstrap functions only |
| `lease_bootstrap` | `LOGIN` | First-administrator procedure (CLI only) | Member of `lease_bootstrap_x` (`INHERIT TRUE, SET FALSE`). `statement_timeout 30s`, `search_path pg_catalog` |
| `lease_bootstrap_definer` | `NOLOGIN` | Owns the bootstrap functions | Table privileges of section 6, own policies `VIA_BOOTSTRAP` |
| `lease_ingest_definer` | `NOLOGIN` | Owns the `ingest.*` job functions | Table privileges of section 6, own policies `VIA_INGEST` |

Changed: `lease_ingest` gets a password (development: generated); `lease_ingest_rw` gets
`CONNECT`. `lease_db_owner` gets `SET` (not `INHERIT`) on the two new definer roles, as on the
existing ones. `lease_fetch` stays without password and privilege (Phase 4).

## 3. Migrations

Forward only, one transaction per file (3a §5). A file that drops a constraint, policy, or
function is named `*.destructive.sql`: nothing in these files deletes data; they replace
constraints and one function signature.

| File | Content |
|---|---|
| `0009_contract_archiving.destructive.sql` | `contracts`: `archived`, `archived_at`, `archived_by`; status check without `archived`; key `(id, city_id, archived)`; trigger "never back to UNASSIGNED"; `users.is_service` |
| `0010_documents_and_pages.destructive.sql` | `contract_documents`; `contract_pages` and `city_suggestions` get `archived`, the three-column foreign key, `ON DELETE RESTRICT`; pages get `document_id` |
| `0011_jobs_runs_fields_chunks.sql` | Schema `ingest`; `ingestion_jobs`; `extraction_runs`; `contract_fields`; `contract_chunks` |
| `0012_login_sources.sql` | `auth_failures.source_hmac` and its index |
| `0013_reference_data.sql` | Permissions `contract:archive`, `contract:reprocess`, `contract:ingest`; system roles with fixed IDs; their permissions; the service principal |
| `0014_grants_and_rls.sql` | Every grant and policy of sections 6 and 7; `ALTER POLICY` on the four existing policies that change |
| `0015_authz_functions.destructive.sql` | Changed and new `authz` functions (section 8.1, 8.2, 8.5); drops the old three-argument `authz.record_auth_failure` |
| `0016_ingest_functions.sql` | `ingest.claim_job`, `heartbeat_job`, `finish_job`, `fail_job` (section 8.4) |
| `0017_bootstrap_functions.sql` | The three bootstrap functions (section 8.3) |
| `0018_maintenance.sql` | `maint.purge_expired()` with the aggregated failure audit (section 8.6) |

**Replacing a function owned by a definer role.** `CREATE OR REPLACE` needs the owner's rights.
The migration grants `CREATE` on the schema to the definer role, switches with
`SET LOCAL ROLE <definer>`, replaces or creates the functions (new ones are then owned by the
definer directly), switches back with `SET LOCAL ROLE lease_db_owner`, and revokes `CREATE`. The
role change ends with the transaction.

**Reference data under `FORCE`.** 0013 inserts catalogue rows the way 0002 did, but the tables
already have `FORCE`: inside its transaction it lifts `FORCE` on `permissions`, `roles`,
`role_permissions`, `users`, `user_roles`, inserts, and sets `FORCE` again (the seed's technique,
reviewed as part of the migration).

## 4. Tables and columns

Every contract-derived table carries `contract_id`, `city_id`, and `archived`, with the foreign key
`(contract_id, city_id, archived) REFERENCES app.contracts (id, city_id, archived) ON UPDATE
CASCADE ON DELETE RESTRICT`. Moving, assigning, archiving, or unarchiving a contract updates its
derived rows in the same transaction; deleting a contract with derived rows is impossible (OPEN-5:
no deletion). All tables: RLS `ENABLE` and `FORCE`.

### 4.1 Changed tables

- `app.contracts`: `archived boolean NOT NULL DEFAULT false`, `archived_at timestamptz`,
  `archived_by uuid REFERENCES app.users ON DELETE RESTRICT`;
  `CHECK (archived = (archived_at IS NOT NULL) AND (archived_at IS NULL) = (archived_by IS NULL))`.
  `status` keeps the lifecycle only: `active | expired | renewed` (archiving is orthogonal; an
  unarchived contract returns to its status). New `UNIQUE (id, city_id, archived)`, the target of
  the derived foreign keys. Trigger `contracts_never_back_to_unassigned` (`BEFORE UPDATE OF
  city_id`): a row whose city is not the reserved city can never get the reserved city again. It
  replaces the `WITH CHECK (city_id <> UNASSIGNED)` of `contracts_authz_update`, which would also
  refuse archiving an unassigned contract; the trigger holds for every role, the owner included.
- `app.users`: `is_service boolean NOT NULL DEFAULT false`. A service principal cannot log in,
  cannot get a session, and is not a valid target of role or city grants.
- `app.contract_pages`: `document_id uuid NOT NULL REFERENCES app.contract_documents ON DELETE
  RESTRICT`; `archived`; the three-column foreign key replaces the two-column one (was `ON DELETE
  CASCADE`); `UNIQUE (document_id, page_number)` replaces `UNIQUE (contract_id, page_number)`:
  pages belong to a document version, and old versions are kept.
- `app.city_suggestions`: `archived`; three-column foreign key, `ON DELETE RESTRICT`.
- `app.auth_failures`: `source_hmac bytea NOT NULL CHECK (octet_length = 32)` — HMAC-SHA-256 of
  the client address under the API's key (domain-separated from the subject HMAC). No address is
  stored.

### 4.2 New tables

`app.contract_documents` — one row per document version (ADR-0006, ADR-0007).

| Column | Type and rule |
|---|---|
| `id` | `uuid` PK |
| `contract_id`, `city_id`, `archived` | derived-table key (above) |
| `version` | `integer > 0`; `UNIQUE (contract_id, version)` |
| `source_item_id` | text 1–256 (Graph item id) |
| `source_etag` | text 1–256 |
| `source_path` | text 1–1024 |
| `source_modified_at` | `timestamptz` |
| `source_modified_by` | text 1–320, as reported by the source (may name a person: confidential, RLS-protected, never logged) |
| `content_sha256` | `bytea`, 32 bytes, `UNIQUE`: a known content is never stored twice (T30) |
| `page_count` | `integer > 0`, NULL until Stage A has counted |
| `created_at` | `timestamptz` |

Also `UNIQUE (id, contract_id, content_sha256)`, the target of the job's foreign key.

`app.ingestion_jobs` (ARCH-9).

| Column | Type and rule |
|---|---|
| `id` | `uuid` PK |
| `contract_id`, `city_id`, `archived` | derived-table key; a job follows its contract when it is assigned or moved (T36) |
| `document_id`, `content_sha256` | `(document_id, contract_id, content_sha256) REFERENCES contract_documents (id, contract_id, content_sha256)`: the job processes exactly that version of that contract |
| `kind` | `sync` \| `reprocess` |
| `reason` | code `^[a-z][a-z0-9_]{1,40}$`, required for `reprocess` |
| `status` | `queued` \| `running` \| `succeeded` \| `failed` \| `integrity_mismatch` \| `dead` |
| `attempts`, `max_attempts` | `0 ≤ attempts ≤ max_attempts`, `max_attempts` 1–10 (default 3) |
| `available_at` | earliest next claim (retry back-off) |
| `claimed_by` | worker label `^[A-Za-z0-9._:-]{1,64}$` |
| `lease_expires_at` | end of the claim; `(status = 'running') = (claimed_by IS NOT NULL AND lease_expires_at IS NOT NULL)` |
| `last_error_class` | code `^[a-z][a-z0-9_]{1,40}$`; never free text |
| `submitted_by` | `uuid NOT NULL REFERENCES users`: who asked (the service principal for sync jobs, the administrator for a re-run). A record, not the source of the loader's access |
| `created_at`, `updated_at` | |

Open statuses: `queued`, `running`. Dead-letter: `dead` (retries exhausted). `failed`: not
retryable. `integrity_mismatch`: page-count difference between Stage A steps (T22). Idempotency:
at most one **open** job per content SHA-256 (partial unique index).

`app.extraction_runs` — one row per processing step of a job.

`id`; derived-table key; `job_id` → `ingestion_jobs`; `document_id` → `contract_documents`;
`stage` code; `status` `running | succeeded | failed`; `error_class` code (only for `failed`);
`started_at`; `finished_at` (`NULL` exactly while `running`). No error text: sanitizing is done by
not storing any.

`app.contract_fields` — extracted values (ADR-0009).

`id`; derived-table key; `document_id`; `extraction_run_id`; `field_name` code; `value_text`
1–2000; `page_number > 0`; `char_start ≥ 0`, `char_end ≥ char_start`; `confidence` 0–1; `source`
`text_layer_repaired | ocr`; `verified boolean NOT NULL DEFAULT false`; `verified_by` → users;
`verified_at`. `CHECK ((verified_by IS NULL) = (verified_at IS NULL))` and
`CHECK (source <> 'ocr' OR NOT verified OR verified_by IS NOT NULL)`: an OCR value is verified only
by a named person; the loader has no `INSERT` on `verified_by` / `verified_at` (T32).

`app.contract_chunks` — retrieval units.

`id`; derived-table key; `document_id`; `extraction_run_id`; `chunk_index ≥ 0`; `text` 1–20000;
`page_from > 0`, `page_to ≥ page_from`; `char_start`, `char_end`; `UNIQUE (extraction_run_id,
chunk_index)`.

Re-processing never deletes: a new run adds new field and chunk rows under its own
`extraction_run_id`; which run is current (the latest succeeded run of the latest version) is a
query rule for Phase 4/5.

### 4.3 Indexes

| Index | Why |
|---|---|
| `<table>_contract_fkey_idx (contract_id, city_id, archived)` on every derived table | The foreign key: the cascade of a move or an archive finds the rows by these three columns. Also the column `archived` of the RLS predicate |
| `<table>_city_id_idx (city_id)` on every derived table with an `lease_app_rw` policy | City branch of the RLS predicate |
| `contract_documents (source_item_id)` | Synchronization lookup (Phase 4) |
| `contract_documents UNIQUE (contract_id, version)` | Latest version of a contract (the detail endpoint's page count) |
| `contract_pages UNIQUE (document_id, page_number)`, `contract_fields (document_id)`, `contract_chunks (document_id)`, `extraction_runs (document_id)`, `ingestion_jobs (document_id)` | Foreign keys |
| `contract_fields (extraction_run_id)`, `contract_chunks UNIQUE (extraction_run_id, chunk_index)`, `extraction_runs (job_id)` | Foreign keys |
| `ingestion_jobs_open_contract_idx (contract_id) WHERE status IN ('queued','running')` | Open jobs per contract (claim, re-process idempotency). The job-scoped RLS branch is **not** correlated: PostgreSQL evaluates it once per statement as a hashed subplan over the open jobs, using any partial index on open jobs (section 12) |
| `ingestion_jobs_open_sha256_key UNIQUE (content_sha256) WHERE status IN ('queued','running')` | Idempotency |
| `ingestion_jobs_queue_idx (available_at, created_at) WHERE status = 'queued'` | Claim order with `FOR UPDATE SKIP LOCKED` |
| `ingestion_jobs_lease_idx (lease_expires_at) WHERE status = 'running'` | Reclaiming a job whose worker died |
| `ingestion_jobs (submitted_by)`, `contract_fields (verified_by) WHERE verified_by IS NOT NULL`, `contracts (archived_by) WHERE archived_by IS NOT NULL` | Foreign keys |
| `extraction_runs_failed_idx (contract_id) WHERE status = 'failed'` | Monitoring failed extractions (database-security §10) |
| `auth_failures (source_hmac, occurred_at)` | Per-source lockout count |

`archived` is a two-valued visibility flag: it is part of every foreign-key index and of the
contracts key, and a separate index on it alone would not be chosen by the planner (section 12).

## 5. Reference data (migration 0013)

Fixed IDs, so the application, the seed, and the tests use the same values:

| Role (`is_system`) | ID | Permissions |
|---|---|---|
| `administrator` | `00000000-0000-0000-0001-000000000001` | `contract:read`, `contract:assign_city`, `contract:change_city`, `contract:archive`, `contract:reprocess`, `user:manage`, `user:manage_cities`, `city:manage` |
| `reader_all` | `00000000-0000-0000-0001-000000000002` | `contract:read`, `contract:read_all` |
| `city_reader` | `00000000-0000-0000-0001-000000000003` | `contract:read` |
| `ingestion_service` | `00000000-0000-0000-0001-000000000004` | `contract:ingest` |

Service principal: user `00000000-0000-0000-0002-000000000001`, subject `service:folder-sync`,
address `folder-sync@service.invalid`, `is_service = true`, role `ingestion_service`.

The role catalogue moves from the development seed (3a §1) into a migration because the bootstrap
procedure needs an `administrator` role in every environment. The administrator's permission set
is the one of OPEN-15 plus archiving and re-processing; `contract:read_all` is not in it (it comes
only through `reader_all`, granted by the bootstrap path).

## 6. Grants

Only what is listed; no `DELETE` on any contract-derived table for anyone (section 7.4).

| Table | `lease_app_rw` | `lease_ingest_rw` (loader) | Definer roles |
|---|---|---|---|
| `users` | unchanged | `SELECT (id, is_active)` | bootstrap: `SELECT (id, email, is_active, is_service)`, `INSERT (external_subject, email, display_name)`, `UPDATE (is_active)`; authz: unchanged plus `SELECT (is_service)` |
| `user_roles` | unchanged | `SELECT (user_id, role_id)` | bootstrap: `SELECT`, `INSERT`, `DELETE` |
| `roles` | — | — | bootstrap: `SELECT` |
| `role_permissions` | unchanged | `SELECT` | bootstrap: `SELECT` |
| `permissions` | unchanged | `SELECT (id, code)` | bootstrap: `SELECT` |
| `contracts` | `SELECT` | `SELECT (id, city_id, archived)` | authz: `SELECT`, `UPDATE (city_id, archived, archived_at, archived_by)` |
| `contract_documents` | `SELECT` | `SELECT`, `UPDATE (page_count)` | authz: `SELECT` |
| `contract_pages` | `SELECT` | `SELECT`, `INSERT` | — |
| `city_suggestions` | `SELECT` | `SELECT`, `INSERT` | authz: `SELECT` (unchanged) |
| `contract_fields` | `SELECT` | `SELECT`, `INSERT` (every column except `verified_by`, `verified_at`) | — |
| `contract_chunks` | `SELECT` | `SELECT`, `INSERT` | — |
| `extraction_runs` | — | `SELECT`, `INSERT`, `UPDATE (status, error_class, finished_at)` | — |
| `ingestion_jobs` | — | `SELECT` | authz: `SELECT`, `INSERT`; ingest: `SELECT`, `UPDATE (status, attempts, available_at, claimed_by, lease_expires_at, last_error_class, updated_at)` |
| `audit_log` | `INSERT` (unchanged) | `INSERT` | bootstrap, ingest: `INSERT` |

Schema usage: `app` to `lease_ingest_rw`, `lease_ingest_definer`, `lease_bootstrap_definer`;
`authz` to `lease_bootstrap_x`, `lease_bootstrap_definer`; `ingest` to `lease_ingest_rw`,
`lease_ingest_definer`.

The loader gets **no** `UPDATE` on `ingestion_jobs` (database-security §4 proposed column-level
`UPDATE`): every job state change goes through the `ingest` functions, which enforce the
transitions. `lease_app_rw` and `lease_ingest_rw` have no `INSERT` on `ingestion_jobs` or
`contract_documents` (T17).

## 7. Row Level Security

Notation of 3a §7 (`CTX`, `HOLDS(code)`, `VIA_AUTHZ`, …). New predicates:

| Name | Expression |
|---|---|
| `ARCHIVE_AWARE_SELECT` | `(NOT archived AND (city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = CTX AND u.is_active) OR (city_id = UNASSIGNED_ID AND HOLDS('contract:assign_city'))))` `OR HOLDS('contract:read_all')` `OR (archived AND HOLDS('contract:archive'))` |
| `JOB_SCOPED(t.col)` | `HOLDS('contract:ingest') AND EXISTS (SELECT 1 FROM app.ingestion_jobs j WHERE j.contract_id = t.col AND j.status = 'running' AND j.lease_expires_at > now())` — `t.col` is `contracts.id` on `contracts`, `<table>.contract_id` elsewhere |
| `OPEN_JOBS` | `HOLDS('contract:ingest') AND status IN ('queued', 'running')` |
| `VIA_INGEST` | `pg_has_role(session_user, 'lease_ingest_rw', 'MEMBER')` |
| `VIA_BOOTSTRAP` | `pg_has_role(session_user, 'lease_bootstrap_x', 'MEMBER')` |

`ARCHIVE_AWARE_SELECT` replaces `CITY_SELECT` everywhere: an archived contract and its derived
rows are invisible to city users and to the assignment queue, and visible (read only) to holders
of `contract:read_all` and of `contract:archive`. `JOB_SCOPED` is the branch of ADR-0007's
addendum: it does not look at `city_id`, so a job keeps its access when the contract is assigned or
moved; a job whose lease has expired gives no access (a crashed worker loses access by itself).
It does not name the specific worker (ARCH-9 open detail, decided here): the claim is a lease, and
the worker label is a record, not a security boundary — all workers run as the same principal.

### 7.1 Policies of `lease_app_rw`

| Table | Command | Predicate |
|---|---|---|
| `contracts` (`ALTER POLICY contracts_app_select`) | SELECT | `ARCHIVE_AWARE_SELECT` |
| `contract_pages` (`ALTER POLICY`) | SELECT | `ARCHIVE_AWARE_SELECT` |
| `city_suggestions` (`ALTER POLICY`) | SELECT | `ARCHIVE_AWARE_SELECT` |
| `contract_documents`, `contract_fields`, `contract_chunks` | SELECT | `ARCHIVE_AWARE_SELECT` |

### 7.2 Policies of `lease_ingest_rw`

| Table | Command | Predicate |
|---|---|---|
| `users` | SELECT | `OWN_USER` |
| `user_roles` | SELECT | `OWN_ROWS` |
| `role_permissions` | SELECT | `OWN_ROLE_PERMISSIONS` |
| `permissions` | SELECT | `ASSIGNED_PERMISSION` |
| `ingestion_jobs` | SELECT | `OPEN_JOBS` |
| `contracts` | SELECT | `JOB_SCOPED(contracts.id)` |
| `contract_documents` | SELECT; UPDATE (`USING` and `WITH CHECK`) | `JOB_SCOPED` |
| `contract_pages`, `city_suggestions`, `contract_fields`, `contract_chunks` | SELECT; INSERT (`WITH CHECK`) | `JOB_SCOPED` |
| `extraction_runs` | SELECT; INSERT; UPDATE | `JOB_SCOPED` |
| `audit_log` | INSERT | `OWN_AUDIT` |

### 7.3 Policies of the definer roles

| Table | Role | Command | Predicate |
|---|---|---|---|
| `contracts` (`ALTER POLICY contracts_authz_update`) | authz | UPDATE | `VIA_AUTHZ` / `VIA_AUTHZ` (the reserved-city guard is now the trigger of 4.1) |
| `contract_documents` | authz | SELECT | `VIA_AUTHZ` |
| `ingestion_jobs` | authz | SELECT; INSERT | `VIA_AUTHZ` |
| `ingestion_jobs` | ingest | SELECT; UPDATE | `VIA_INGEST` |
| `audit_log` | ingest | INSERT | `VIA_INGEST AND actor_user_id IS NULL` |
| `users` | bootstrap | SELECT; INSERT; UPDATE | `VIA_BOOTSTRAP` |
| `user_roles` | bootstrap | SELECT; INSERT; DELETE | `VIA_BOOTSTRAP` |
| `roles`, `role_permissions`, `permissions` | bootstrap | SELECT | `VIA_BOOTSTRAP` |
| `audit_log` | bootstrap | INSERT | `VIA_BOOTSTRAP AND actor_user_id IS NULL` |

### 7.4 No deletion

No role has `DELETE` or `TRUNCATE` on a contract or contract-derived table, and no table holds a
`DELETE` policy for such a table. The `DELETE` privileges that exist are on authorization and
system tables, for revocation, logout, and the purge: `user_roles` (authz, bootstrap),
`user_cities` (authz), `sessions` (authz, maint), `auth_failures` and `rate_limit_state` (maint).
A test pins exactly this list. The owner role holds every privilege as owner, but with `FORCE`
and no owner policy it reaches no row.

## 8. Functions

All `SECURITY DEFINER`, `SET search_path = pg_catalog, pg_temp`, schema-qualified objects,
`EXECUTE` revoked from `PUBLIC` and granted to one group role. Refusals are returned codes and
audited, as in 3a §8.

### 8.1 Changed `authz` functions

| Function | Change |
|---|---|
| `resolve_login(text)` | Service principals never resolve. **Failures are no longer audited per attempt** (F-51): the failure audit is aggregated by the purge (8.6); a success is audited as before |
| `create_session(...)`, `resolve_session(bytea)` | Refuse / ignore service principals |
| `grant_role`, `revoke_role` | New guard `rejected:reserved_role` for a role carrying `contract:read_all` or `contract:ingest` (checked before `exceeds_actor`), so an administrator who holds `read_all` still cannot grant or revoke it; a service principal target is `rejected:unknown_user` |
| `grant_city`, `revoke_city` | A service principal target is `rejected:unknown_user` |
| `assign_contract_city`, `move_contract` | An archived contract is `rejected:archived` (added during implementation: an archived contract is neither assigned nor moved; unarchive first) |

New helper `authz._can_read_contract(actor, contract_id) → boolean`: the `ARCHIVE_AWARE_SELECT`
rule written for one contract (a definer function bypasses the caller's RLS, so it must check).

### 8.2 Archiving and re-processing (`EXECUTE` to `lease_app_rw`)

| Function | Rules |
|---|---|
| `authz.archive_contract(contract_id, reason)` | `contract:archive`; reason in `erroneous_document`, `duplicate`, `not_a_contract`, `other` (else `invalid_argument`); unknown or not readable → `invalid_contract`; already archived → `no_change`; sets `archived`, `archived_at`, `archived_by`; derived rows follow by cascade; one audit row with the reason code |
| `authz.unarchive_contract(contract_id, reason)` | `contract:archive`; reason in `archived_in_error`, `other`; not archived → `no_change`; clears the three columns |
| `authz.request_reprocess(contract_id, reason)` | `contract:reprocess`; reason in `model_change`, `extraction_error`, `other`; not readable → `invalid_contract`; archived → `archived`; no document → `no_document`; an open job for the latest version's content → `no_change`; else inserts one `reprocess` job for the latest version, `submitted_by` = actor; one audit row with the job ID (T37) |

### 8.3 Bootstrap (`EXECUTE` to `lease_bootstrap_x`, owner `lease_bootstrap_definer`)

| Function | Rules |
|---|---|
| `authz.bootstrap_administrator(email, display_name)` | Serialized by a transaction advisory lock. **Only when no active user holds `user:manage`**; otherwise `rejected:administrator_exists`. Email `^[^@\s]+@[^@\s]+$`, 3–320; name 1–200. An existing non-service user with that address is activated; otherwise a user is created with the provisional subject `pending:<random UUID>` (no address in the subject column; bound to the identity provider's subject at the first OIDC login, ADR-0012, not built yet). Grants `administrator`. One audit row (`bootstrap.administrator`, no actor, target user) |
| `authz.bootstrap_grant_read_all(email)` | The target must be an active, non-service user holding `user:manage` (the administrator, OPEN-16), else `not_administrator` / `unknown_user`; already holding `reader_all` → `no_change`; grants `reader_all`; audited |
| `authz.bootstrap_revoke_read_all(email)` | Removes `reader_all`; `no_change` if absent; audited |

Production procedure (README and database-security §4): the operator runs the bootstrap tool
once, from a machine that can reach the database, with `LEASE_DB_BOOTSTRAP_PASSWORD` set only in
that shell; then rotates or disables the `lease_bootstrap` password. The tool prints result codes
only, never the address.

### 8.4 Job functions (`EXECUTE` to `lease_ingest_rw`, owner `lease_ingest_definer`)

They act on job state only and read no contract data; the loader reaches contract data only
through the `JOB_SCOPED` policies, with the service principal as `app.user_id`.

| Function | Rules |
|---|---|
| `ingest.claim_job(worker, lease_seconds)` → job id or NULL | Worker label pattern, lease 30–3600 s. Picks with `FOR UPDATE SKIP LOCKED` the oldest job that is `queued` and available, or `running` with an expired lease. A job whose attempts are exhausted becomes `dead` instead (audited) and the next one is tried. Sets `running`, `claimed_by`, `lease_expires_at`, `attempts + 1`. Audited (`job.claim`) |
| `ingest.heartbeat_job(job, worker, lease_seconds)` → boolean | Extends the lease of the worker's own running job whose lease has not expired |
| `ingest.finish_job(job, worker)` → boolean | Own running job with a live lease → `succeeded`; claim cleared; audited |
| `ingest.fail_job(job, worker, error_class, retryable)` → new status or NULL | `integrity_mismatch` → that status; not retryable → `failed`; attempts exhausted → `dead`; else back to `queued` with `available_at = now() + min(60 s × 2^attempts, 1 h)`; claim cleared; audited |

### 8.5 Login limits (`EXECUTE` to `lease_app_rw`)

| Function | Rules |
|---|---|
| `authz.check_auth_lockout(subject_hmac, max, window)` | Unchanged (per subject) |
| `authz.check_source_lockout(source_hmac, max, window)` → seconds | Same rule per source |
| `authz.record_auth_failure(subject_hmac, source_hmac, max, source_max, window, circuit_threshold, circuit_window)` → seconds | First checks the **global circuit**: fixed windows of `circuit_window` seconds; if the current window holds more than `circuit_threshold` failures the circuit is open for the rest of it and the whole next window; if the previous window did, for the rest of the current one. Open → returns the seconds left and **records nothing**. Closed → inserts one failure row; audits `auth.lockout` when the subject reaches `max`, `auth.source_lockout` when the source reaches `source_max`, `auth.circuit_open` when the window passes the threshold; returns the circuit's seconds (non-zero if this failure opened it) |

The API answers `429` with `Retry-After` when the subject or the source is locked (before
verification) and when `record_auth_failure` returns a non-zero value; otherwise a failure is the
same `401` as before. Known users are not affected by the circuit: it only changes the answer for
attempts that fail.

### 8.6 Purge (`maint.purge_expired()`, unchanged privileges)

Before deleting failure rows, writes **one audit row per (subject HMAC, 15-minute window)**
(`auth.login_failures`, outcome `failed`, detail: window start, window seconds, failure count,
distinct source count; no HMAC). It deletes only failure rows of completed windows that are at
least 15 minutes old (cutoff: start of the current 15-minute window minus 15 minutes), so each
window is aggregated exactly once. Sessions and rate-limit rows as before. The maintenance policy
on `auth_failures` (older than 15 minutes) is unchanged.

## 9. Application

### 9.1 Maintenance worker

`python -m lease_rag.infrastructure.worker`: a loop that runs `maint.purge_expired()` every
`LEASE_PURGE_INTERVAL_SECONDS` (default 300, range 60–3600) on a fresh connection as `lease_maint`,
logs the counts only, logs a failure by its error type only and continues, and stops on
`SIGTERM`/`SIGINT`. The scheduler (`run_forever`) takes the clock and the sleep function as
arguments, so tests drive it with a fake clock. Compose service `worker` (same image, profile
`api`, `restart: unless-stopped`, read-only file system, image healthcheck disabled because the
worker serves no HTTP).

### 9.2 Login

`SessionService.login(authenticator, username, source_address)`. The source address is the socket
peer; `X-Forwarded-For` is read only when `LEASE_TRUSTED_PROXIES` (JSON list of addresses or
networks) is set **and** the peer is in it, and then the right-most address that is not a trusted
proxy is used; anything malformed falls back to the peer. Uvicorn's own proxy-header handling is
switched off (`--no-proxy-headers`), so only this rule decides. New settings:
`trusted_proxies` (default empty), `login_source_max_failures` (20), `login_circuit_threshold`
(50), `login_circuit_window_seconds` (300).

### 9.3 Audit of `read_all`-only reads (OPEN-16)

`GET /contracts` and `GET /contracts/{id}` write one audit row per returned contract that the
caller could not read without `contract:read_all`, i.e. not (not archived and (city among the
caller's cities, or unassigned with `contract:assign_city`)) and not (archived with
`contract:archive`): `actor_user_id` = caller, `action` `contract.read`, `outcome` `ok`,
`reason_code` `read_all`, `target_type` `contract`, `target_id` = contract ID, `detail`
`{"operation": "list" | "get"}`. No contract content. The detail endpoint's page count (a
derived-row read) is covered by the `get` row of the same contract. Rows are written in the
request's own transaction. Responses gain `archived: boolean`.

### 9.4 Bootstrap tool

`python -m lease_rag.infrastructure.bootstrap administrator --email … --display-name …`,
`grant-read-all --email …`, `revoke-read-all --email …`. Connects as `lease_bootstrap`
(`LEASE_DB_BOOTSTRAP_PASSWORD`); exit code 0 for `ok`, 1 otherwise; logs the result code only.
Compose tool service `bootstrap` with only that credential.

### 9.5 Seed

Uses the fixed role IDs of section 5 (inserts no roles), gives the development administrator
`administrator` and `reader_all`, and adds per contract: document version 1 (synthetic provenance,
SHA-256 of a synthetic string), its pages, one `succeeded` sync job submitted by the service
principal, one `succeeded` extraction run, one field, one chunk.

## 10. Rate limit (ADR-0010 addendum, F-52)

General API limit: 120 requests per minute per user, fixed one-minute window, state in
PostgreSQL (unchanged code). Chat: 10 requests per minute per user and at most 2 in flight, when
chat exists (Phase 6). Recorded as an addendum in ADR-0010.

## 11. CI

- **Snapshot summary (F-62).** In `docs-check`, on pull requests: if
  `tests/db/snapshots/security.json` differs from the base commit, `scripts/ci/snapshot_diff.py`
  writes the added, removed, and changed roles and attributes, memberships, table and column
  grants, policies, functions, and default privileges to the job summary. Standard library only;
  unit tests in `tests/ci/`.
- **One image per run (F-61).** Without any new action: `python-quality` builds the API image once
  (`docker build`, tag `lease-rag-api:local`); compose uses that tag for every service, so
  `migrate` and `seed` reuse it; the non-root check and the two Trivy image steps move from
  `image-scan` into `python-quality`, which is renamed accordingly; the `image-scan` job is removed
  and `ci-summary` updated. The checks themselves are unchanged.

## 12. Query plans

Recorded on the development database (synthetic seed: 10 contracts, one row per derived table
each; PostgreSQL 17), `EXPLAIN (ANALYZE, BUFFERS)`, with `enable_seqscan` on and off.

(a) Loader `SELECT id, chunk_index FROM app.contract_chunks WHERE contract_id = $1` as
`lease_ingest`, context = service principal, one running job for that contract:

```text
Index Scan using contract_chunks_contract_fkey_idx on contract_chunks (actual rows=1 loops=1)
  Index Cond: (contract_id = '…'::uuid)
  Filter: ((InitPlan 4).col1 AND (ANY (contract_id = (hashed SubPlan 14).col1)))
  InitPlan 4            -- HOLDS('contract:ingest'), once per statement
  SubPlan 14            -- contracts with a running job and a live lease, once per statement
    ->  Index Scan using ingestion_jobs_open_sha256_key on ingestion_jobs j (actual rows=1 loops=1)
          Filter: (... AND (status = 'running') AND (lease_expires_at > now()))
```

The job branch is a **hashed subplan evaluated once per statement**, not a per-row correlated
lookup: its cost is one scan of the open jobs, whatever the number of protected rows. The planner
picks one of the two partial indexes on open jobs (`ingestion_jobs_open_sha256_key` here;
`ingestion_jobs_open_contract_idx` has the same predicate); both hold only queued and running
jobs. The plan is the same with `enable_seqscan` off. To re-check at Phase 4 volumes.

(b) `GET /contracts` list statement as `lease_app`, context = `city_a` (Riyadh, which holds the
archived SYN-0010):

```text
Seq Scan on contracts c (actual rows=5 loops=1)                 -- enable_seqscan on
  Filter: (((NOT archived) AND ((ANY (city_id = (hashed SubPlan 2).col1)) OR (unassigned AND
           assign_city))) OR read_all OR (archived AND archive))
  Rows Removed by Filter: 5
Index Scan using contracts_contract_number_key on contracts c   -- enable_seqscan off
  Filter: (same)
```

Archived filtering is a row filter inside the RLS predicate; the caller's cities and permissions
are hashed subplans or init plans computed once per statement. The list walks the contract number
(keyset order) and filters; with about 1,000 contracts no extra index is justified (CLAUDE.md
rule 13). SYN-0010 is among the removed rows.

## 12a. Changes made during implementation

- `assign_contract_city` and `move_contract` refuse an archived contract (`rejected:archived`).
- The bootstrap subject is `pending:<random UUID>`, not `email:<address>` (8.3).
- Setting ranges: `login_failure_window_seconds` at most 900 (the purge aggregates 15-minute
  windows and must not delete failures still inside a lockout window);
  `login_circuit_window_seconds` 60–450 (the circuit spans at most two windows, so at most 900 s).
- `exceeds_actor` is no longer reachable for the administrator: every permission that is not
  reserved is in the `administrator` role. The guard stays for other roles; its test uses a
  temporary role.
- `request_reprocess` is built; `ingest.enqueue_document` stays deferred to Phase 4 (section 1).
- The worker does not wait after its last run when `max_runs` is set (tests only).

## 13. Test map

New test files under `tests/db/`; T-numbers of database-security §15. New numbers T46–T51 are
added there.

| Test | Where | What |
|---|---|---|
| T3 | `test_rls_catalog.py` | Every new and changed policy pinned to an approved predicate |
| T14 | `test_snapshot.py` | Snapshot regenerated; the PR lists every change |
| T17 | `test_ingest_jobs.py` | Loader cannot insert or update jobs (no `submitted_by` / `contract_id` change); `lease_app` cannot insert a contract, document, or job |
| T22 | `test_ingest_jobs.py` | `fail_job(..., 'integrity_mismatch', …)` ends the job in that status |
| T29 (part) | `test_no_delete.py` | No role can delete contract data; the sync path itself is Phase 4 |
| T30 (part) | `test_derived_tables.py` | A known content SHA-256 cannot be stored twice; a second open job for the same content is refused |
| T31 | `test_ingest_access.py` | No running job → the loader reads and writes zero rows of a contract and its derived tables, whatever the city; with a running job → that contract only; expired lease → nothing; the service principal holds no `contract:read_all` and cannot log in |
| T32 (part) | `test_derived_tables.py` | An OCR field cannot be verified without `verified_by`; the loader cannot set `verified_by`; pages carry their text source |
| T36 | `test_ingest_access.py` | Assigning and moving the contract during a running job: the loader keeps access, its new rows carry the new city; after `finish_job` access ends on the next query |
| T37 | `test_archive_reprocess.py` | `request_reprocess`: permission, readable contract, inactive actor, archived, idempotency, one job, one audit row; one call per contract opens one job each |
| T46 | `test_archive_reprocess.py`, `test_rls_access.py` | Archived contract and derived rows hidden from city users and the assignment queue; visible read-only to `read_all` and `contract:archive` holders; archive/unarchive refusals, reasons, cascade, audit |
| T47 | `test_no_delete.py` | Exactly the `DELETE` privileges of section 7.4; no `DELETE` policy on contract data; the reserved-city trigger holds even for the owner |
| T48 | `test_bootstrap.py` | Bootstrap succeeds only without an active administrator, then refuses; creates or activates; audit; only `lease_bootstrap` can execute; the tool |
| T49 | `test_bootstrap.py`, `test_authz_cities.py` | `read_all` (and `contract:ingest`) not grantable or revocable by administrators, even one who holds `read_all`; grantable only to the administrator by the bootstrap path |
| T50 | `test_login_abuse.py`, `tests/unit/test_source_address.py` | Per-source lockout; `X-Forwarded-For` ignored without a trusted proxy and used only from a listed peer; circuit opens above the threshold and answers `429` for unknown subjects for the next window while a known user still logs in; one aggregated audit row per subject and window; purge removes the failure rows |
| T51 | `test_api_contracts.py` | Reads allowed only by `read_all` write one audit row per contract with the operation and no content; reads allowed by the reader's own cities write none |
| Extra | `tests/unit/test_worker.py` | Scheduler with a fake clock: interval, overrun, failure logged and loop continues, stop; counts-only logging |
| Extra | `tests/ci/test_snapshot_diff.py` | The snapshot summary |
| Extra | `test_jobs.py` | Worker main against the real database; bootstrap tool |
