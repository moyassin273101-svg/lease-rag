# Lease-RAG — Database Security Architecture

| | |
|---|---|
| Status | **Proposed** — design only. Nothing in this document has been implemented. |
| Phase | Phase 1 — decisions and data reality check |
| Scope | PostgreSQL + pgvector data layer for ~1,000 Arabic lease contracts |
| Companion | [rbac-authorization.md](rbac-authorization.md) — RBAC model, entities, API enforcement |
| Guidance used | OWASP ASVS (V4 Access Control, V5 Validation, V7 Logging, V8 Data Protection), OWASP Database Security Cheat Sheet, PostgreSQL security documentation, CIS PostgreSQL Benchmark (where applicable) |

SQL in this document is **illustrative**. It shows intent and is not a migration. No database, role,
table, or extension has been created.

Items marked **[OPEN-n]** depend on a business decision listed in [section 16](#16-open-business-decisions).

---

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
| Users, departments, department membership, roles, permissions | Restricted | Controls who sees what |
| Audit log | Restricted | Tamper-resistance required |

The contracts are Saudi lease contracts, so the Personal Data Protection Law (PDPL) probably applies.
That must be confirmed with legal **[OPEN-7]**.

## 2. Security principles and how they apply

| Principle | Applied as |
|---|---|
| Least privilege | Four separated roles (five if the proposed ingestion role is adopted, section 4); the runtime role holds DML only on the tables it needs |
| Defense in depth | API authorization **and** PostgreSQL RLS enforce the same boundary independently |
| Secure by default | New tables get RLS enabled and no grants until explicitly added |
| Deny by default | No policy match = no rows. Missing user context = no rows |
| Separation of duties | Owner, migrator, runtime, reporting, and ingestion (if adopted) never share credentials |
| Data minimization | Only fields needed for retrieval and answering are extracted and stored **[OPEN-6]** |
| Secure configuration | localhost binding in dev, TLS in production, SCRAM authentication, timeouts |
| Auditable access | Authorization events and administrative actions are logged without contract content |

## 3. Authorization and isolation model

Decided 2026-12-13 by the project lead: **single organization**
([ADR-0001](../adr/0001-single-organization.md)) and **department-based access**
([ADR-0002](../adr/0002-department-based-access.md)). Schema details are final only in Phase 3.

- The system uses permission-based RBAC (see [rbac-authorization.md](rbac-authorization.md)).
  RBAC decides *what operation* a user may perform.
- Department membership decides *which contracts* the operation may touch. A contract belongs to
  exactly one department (`contracts.department_id NOT NULL`). A user belongs to at most one
  department (`users.department_id`, nullable).
- A user may read a contract only if they are **active** and either belong to the contract's
  department or hold the permission `contract:read_all`. A user with no department sees no
  contracts unless they hold `contract:read_all`. An inactive user sees nothing.
- `contract:read_all` is read-only: it widens `SELECT` policies only. Write policies use the
  department branch alone (§5.4).
- There is no tenant model and no `organization_id` (ADR-0001).
- Knowing a contract ID, contract number, or department ID grants nothing.

**Derived data follows the contract.** Every contract-derived child table carries `contract_id`
**and** `department_id`, with a composite foreign key `(contract_id, department_id)` →
`contracts (id, department_id)` `ON UPDATE CASCADE`, and `contracts` has `UNIQUE (id, department_id)`.
Moving a contract to another department moves all its derived rows in the same transaction; the
change takes effect on the next query. Moves and department-membership changes go only through the
`authz` functions ([rbac-authorization.md §6](rbac-authorization.md#6-who-can-change-authorization-data)).

> Superseded by ADR-0002: the per-contract grant table `contract_access` (earlier baseline) is
> removed from the v1 design. Per-contract and temporary grants are deferred; adding them needs a new ADR.

## 4. Database roles and privileges

Privileges are held by `NOLOGIN` group roles. Login roles are members and hold nothing directly.

| Role | Type | Purpose | Key attributes |
|---|---|---|---|
| `lease_db_owner` | Group, `NOLOGIN` | Owns the database, schemas, and all objects | `NOSUPERUSER NOCREATEROLE NOBYPASSRLS`. Cannot connect. Never in any application config |
| `lease_migrator` | `LOGIN` | Runs reviewed migrations | `NOINHERIT` member of `lease_db_owner`; migrations run `SET ROLE lease_db_owner` so objects are owned by the owner role. Credentials exist only in the migration pipeline |
| `lease_app_rw` | Group, `NOLOGIN` | Runtime privilege set | `SELECT/INSERT/UPDATE/DELETE` on specific tables only. Column-level `SELECT` on the access-lookup columns (rules below), no write on them. On the ingestion job table: `INSERT` only, with `WITH CHECK (submitted_by = current user AND the contract is in the user's department)`, no `UPDATE` of status/progress columns (specified, not granted until Phase 3; architecture ARCH-9). No DDL |
| `lease_app` | `LOGIN` | FastAPI runtime | Member of `lease_app_rw`. `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`. Owns nothing |
| `lease_ro` | Group, `NOLOGIN` | Reporting privilege set | `SELECT` on approved tables/views only |
| `lease_readonly` | `LOGIN` | Approved reporting | Member of `lease_ro`. `NOBYPASSRLS`. `default_transaction_read_only = on`. Created only if a reporting need is confirmed **[OPEN-9]** |
| `lease_ingest_rw` | Group, `NOLOGIN` | **Proposed.** Ingestion privilege set | `SELECT` on `contracts` and `contract_documents`; `SELECT/INSERT/UPDATE/DELETE` only on `contract_pages`, `contract_fields`, `contract_chunks`, `chunk_embeddings`, and `extraction_runs`; on the ingestion job table (not named yet, architecture ARCH-9) `SELECT` plus column-level `UPDATE` on status/progress columns only, never `submitted_by`; column-level `SELECT` on the access-lookup columns (rules below); `INSERT` on the audit table. No DDL, no access to chat tables, no write on RBAC tables, `departments`, or the access-lookup columns. Gets its own policies per command, only for the commands granted here, with the same predicate text as `lease_app_rw` for that command (§5.2) |
| `lease_ingest` | `LOGIN` | **Proposed.** Ingestion worker, Stage B ("load") only, outside the API process | Member of `lease_ingest_rw`. `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`. Owns nothing. Runs Stage B only; Stage A (steps A0 validate, A1 parse/render, A2 OCR) runs in separate sandboxes and holds **no** database credentials ([ADR-0004](../adr/0004-mixed-pdfs-sandboxed-stage-a.md), architecture §4). Stage B fails a job with status `integrity_mismatch` and loads nothing if the A0 page count differs from the pages produced by A1/A2. Each job sets `app.user_id` (transaction-local) only from the job row's `submitted_by`, which the API writes from the session and this role cannot change. Credentials exist only in the Stage B worker. Bulk re-processing without a requesting user is unresolved (architecture ARCH-8; `contract:read_all` is read-only and does not cover it) |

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
  `departments`, `users.department_id`, `users.is_active`, or `contracts.department_id` (a contract
  gets its department on insert, checked by `WITH CHECK`; moves go through the `authz` functions).
  See [rbac-authorization.md §6](rbac-authorization.md#6-who-can-change-authorization-data).
- **Access-lookup columns.** `lease_app_rw` and `lease_ingest_rw` get column-level `SELECT` on
  exactly the columns the department predicate reads (§5.4): `users (id, department_id, is_active)`,
  `user_roles (user_id, role_id)`, `role_permissions (role_id, permission_id)`,
  `permissions (id, code)`. RLS on `users` and `user_roles` limits these roles to the current
  user's own rows. Writes go only through the `authz` functions.
- **`authz` functions** (decided P-04). Every one is `SECURITY DEFINER`, owned by a `NOLOGIN` role,
  has a pinned `search_path`, and has `EXECUTE` revoked from `PUBLIC` and granted only to
  `lease_app_rw`. It reads the actor from the transaction context and writes its audit row in the
  same transaction. Named so far:
  - `authz.resolve_login(external_subject text) RETURNS uuid`: the user ID for an **active** user,
    otherwise `NULL`, with no distinction between an unknown and an inactive subject. Every call is
    audited without the subject value in plain text (§5.3). First-login user creation is a separate
    `authz` function whose rules stay under **[OPEN-14]**.
  - `authz.move_contract(contract_id, target_department_id)`: the **only** way to move a contract.
    Checks `contract:change_department` for the actor, rejects inactive actors and unknown
    departments, performs the move (derived rows follow via the composite FK cascade, §3).
    `lease_app` has no `UPDATE` privilege on `contracts.department_id`, and the `UPDATE` policy's
    `WITH CHECK` blocks writing a row into another department.
  - `authz.grant_role`, `authz.set_user_department` and the other management functions
    ([rbac-authorization.md §6](rbac-authorization.md#6-who-can-change-authorization-data)).
- Superseded by ADR-0002: column-level `SELECT` on `contract_access` (P-02 decision D-3).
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
the ingestion job table (architecture ARCH-9). `users` and `user_roles` are also RLS-protected
(own rows only for the group roles), because the access predicate reads them.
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
if adopted). For a given command, the predicate text is identical across roles. There is no catch-all policy:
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
-- Illustrative (ADR-0002). Final form in Phase 3.
-- One policy per command and per group role; lease_ingest_rw gets its own with the same predicate.
CREATE POLICY contract_chunks_select ON app.contract_chunks
  FOR SELECT TO lease_app_rw
  USING (
    -- branch 1: the current active user's department
    department_id = (SELECT u.department_id
                     FROM app.users u
                     WHERE u.id = current_setting('app.user_id', true)::uuid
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
  );
```

- Both subqueries are **uncorrelated** (they do not reference the protected row), so they are
  expected to run once per statement. Confirm with `EXPLAIN (ANALYZE, BUFFERS)` as `lease_app` in Phase 3.
- A `NULL` department (user without a department) never equals a contract's department, so branch 1
  returns nothing for that user. An unset `app.user_id` makes both branches false.
- `INSERT`, `UPDATE`, and `DELETE` policies use **branch 1 only**: `contract:read_all` never allows
  writes. `INSERT` and `UPDATE` policies use `WITH CHECK` so a row cannot be written into, or moved
  into, a department the user does not belong to. A contract changes department only through
  `authz.move_contract` (§4; decided P-04).
- **Reading the lookup tables.** The subqueries run with the querying role's rights and are subject
  to RLS. `users` and `user_roles` have RLS `ENABLE` + `FORCE` with a `SELECT` policy per group role
  limited to the current user's own rows, for example
  `USING (id = current_setting('app.user_id', true)::uuid)` on `users`. The group roles hold only
  the column-level `SELECT` from section 4.
- If Phase 3 measurements show the subqueries are too slow, the fallback (carried over from P-02)
  is a `STABLE SECURITY DEFINER` predicate function that reads `app.user_id` itself (it takes no
  user parameter), owned by a `NOLOGIN` role with a pinned `search_path`. Measure first; it is not
  adopted now.
- Superseded by ADR-0002: the `contract_access` predicate and its own-rows `SELECT` policy (P-02 D-3).
- Every child table carries `contract_id` and `department_id` directly, so its policy compares one
  indexed column and does not join through other RLS-protected tables.
- Soft-deleted contracts (if soft delete is chosen, **[OPEN-5]**) are excluded inside the policy,
  not in application `WHERE` clauses.
- `chat_sessions` / `chat_messages` are restricted to their owning user.
- Views are created `WITH (security_invoker = true)` so they do not run with the owner's rights.
- Any `SECURITY DEFINER` function has a pinned `search_path`, is owned by a `NOLOGIN` role, and has
  `EXECUTE` revoked from `PUBLIC`.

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

- **Lineage.** Every page, field, chunk, and embedding row has `NOT NULL` `contract_id` and
  `department_id` (composite foreign key to its contract, §3), plus page number(s) and character
  offsets, so each answer can be traced to its source.
- **Same policy for derived data.** Text, chunks, embeddings, fields, and metadata use the same
  department predicate as the contract row (§5.4).
- **Original PDFs.** Storage location is undecided **[OPEN-8]**. If files live outside PostgreSQL,
  the object store needs the same authorization boundary, and the database stores only a reference
  and a content hash.
- **Logging.** Application and database logs never contain contract text, chunk text, extracted
  fields, or user questions. Logs carry IDs, counts, durations, and outcome codes.
- **Chat history.** Messages store references to the chunks used, not copies of chunk text, so a
  contract that was deleted, or moved out of the user's department, is not readable through old citations. Generated answers still
  contain contract content, so chat tables are confidential and retention-bound **[OPEN-4]**.
- **Failed extraction.** Failures are recorded in `extraction_runs` with status and error class.
  They are never dropped silently. Error text is sanitized so it does not carry contract content.

### Retention and deletion

- Deleting a contract removes its documents, pages, fields, chunks, and embeddings in the same
  transaction (`ON DELETE CASCADE` on child foreign keys, or an explicit ordered delete).
- A deleted contract, a contract moved to another department, or a user moved or deactivated stops
  appearing in (or seeing) retrieval on the next query, because RLS evaluates current rows on every
  query. No separate vector store exists that could go stale.
- If soft delete is used, RLS hides the rows at once and a scheduled purge hard-deletes them after
  the retention period.
- Deleted data persists in backups and WAL until those expire. Backup retention therefore sets the
  real upper bound on deletion **[OPEN-4]**, **[OPEN-10]**.
- Hard delete vs. soft delete, retention periods, and legal hold are business decisions **[OPEN-5]**.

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
- If read-only SQL generation is ever introduced, it requires a separate design: a dedicated
  read-only role, a parser-based validator (single `SELECT`, allow-listed schemas, tables, columns,
  and functions), RLS still in force, row and time limits, and a security review before release.

## 9. Vector retrieval security (pgvector)

- Embeddings live in PostgreSQL next to the chunks, so they fall under the same RLS policies. There
  is no separate vector store with its own access model.
- Every embedding row has `chunk_id`, `contract_id`, and `department_id` (`NOT NULL`, foreign keys;
  composite foreign key to the contract, §3). The chunk/contract pair is constrained to match the
  parent chunk, so an embedding cannot point at a chunk of another contract.
- Vector search runs under the department predicate (§5.4): it never returns chunks of another
  department unless the user holds `contract:read_all`.
- Authorization is a SQL predicate applied by the database. Similarity is ranking only and is never
  an access decision.
- The retrieval service also checks the result set against the user's access before building the
  prompt. Two layers, tested separately.
- **Filtered approximate search.** HNSW and IVFFlat apply filters after the index scan. With RLS, a
  user whose department has few contracts may get fewer than `k` results or none. This is a recall
  issue, not a leak. Options to evaluate at implementation: iterative index scans (pgvector 0.8+, to
  be verified against the installed version), exact search for small authorized sets (1,000
  contracts makes this realistic), or partitioning by `department_id`. The answer must never be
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
| `department_id` on `contracts` and on every contract-derived child table | B-tree on `(department_id)` | Column of the RLS predicate on every protected row access. Together with the lookups below, the most important indexes in the system |
| Composite FK `(contract_id, department_id)` on every child table | B-tree on `(contract_id, department_id)` (an existing index leading with `contract_id` may serve; confirm with `EXPLAIN`) | Foreign key; `ON UPDATE CASCADE` when a contract moves; cascade deletes |
| `contracts` | `UNIQUE (id, department_id)` | Target of the composite foreign keys |
| `users` | B-tree on `(department_id)`; PK on `id` serves the predicate lookup | Department membership; moving users |
| `user_roles` | `UNIQUE (user_id, role_id)` + B-tree on `(role_id)` | Permission resolution per request and the `contract:read_all` branch |
| `role_permissions` | `UNIQUE (role_id, permission_id)` + B-tree on `(permission_id)` | Same |
| `permissions.code`, `roles.name`, `departments.name`, `users` login identifier | `UNIQUE` | Integrity and lookup |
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

## 11. Secrets management

- No password, connection string, or key in source code, migrations, Docker files, or documentation.
- `.env` is git-ignored. `.env.example` contains placeholders only.
- Separate credentials for `lease_migrator`, `lease_app`, `lease_ingest` (if adopted), and `lease_readonly`, and separate sets
  per environment. Development credentials are never reused in production.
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
| Role / permission changes, department membership changes, contract moves between departments | Application audit table: actor, target, action, before/after IDs, time |
| `contract:read_all` assignment and removal | Application audit table, always; holder count reportable (ADR-0002) |
| Denied authorization attempts | Application audit table, with reason code |
| Sensitive document access | Application audit table: user, contract ID, operation. Level of detail **[OPEN-13]** |
| Administrative operations | PostgreSQL log + audit table |

Never logged: passwords, tokens, connection strings, contract text, chunk text, extracted personal
fields, user question text. `log_min_duration_statement` and similar settings must be configured so
bind parameters are not written to logs (`log_parameter_max_length = 0`).

The audit table is append-only for `lease_app` (insert, no update or delete). Security log
retention is a business decision; 12 months is proposed as a starting point **[OPEN-13]**.

## 15. Security testing

Required automated tests, run against a real PostgreSQL instance once one exists:

| # | Test | Level |
|---|---|---|
| T1 | `lease_app` cannot `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, create roles, or grant | SQL |
| T2 | `lease_app`, `lease_readonly`, and `lease_ingest` (if adopted) are not superuser, not `BYPASSRLS`, own no tables | SQL |
| T3 | Every table in the application schema has RLS enabled **and** forced, and at least one policy. Every policy on a protected table contains the approved access predicate for that table, and no policy has `USING (true)` or `WITH CHECK (true)` | SQL (catalog) |
| T4 | Query with no user context returns zero rows on every protected table | SQL |
| T5 | A user in department A cannot select, update, or delete department B's contracts, documents, pages, fields, chunks, embeddings, or extraction runs; no user can read another user's chats | SQL + API |
| T6 | Vector search never returns another department's chunks (unless the user holds `contract:read_all`) | SQL + retrieval service |
| T7 | Deleting a contract removes it and all derived rows from retrieval in the next query | SQL + API |
| T8 | Requesting an unauthorized contract by ID or contract number returns the same response as a non-existent one | API |
| T9 | Client-supplied user ID, role, or permission in body, query, or header is ignored | API |
| T10 | SQL injection payloads in every string parameter are treated as data | API |
| T11 | Forced database errors produce no SQL, schema names, or secrets in the response | API |
| T12 | Sequential requests from different users on one pooled connection do not share context | Integration |
| T13 | `lease_app` and `lease_ingest` (if adopted) cannot write to RBAC tables, `departments`, `users.department_id`, `users.is_active`, or `contracts.department_id` (except a contract's department on insert, by `WITH CHECK`), or `UPDATE`/`DELETE` audit rows; `lease_ingest` has no access to chat tables | SQL |
| T14 | After all migrations, the grants, policies, and role attributes match an approved snapshot | CI |
| T15 | LLM tool arguments cannot change the acting user or widen scope | Retrieval service |
| T16 | Ingestion Stage A steps A0, A1, and A2 have no DB credentials in their environment; A0 and A1 have no network access; A2 has none with local OCR, and egress only to the approved endpoint with hosted OCR | Integration |
| T17 | The ingestion role cannot change a job's `submitted_by`; a job runs only as its `submitted_by` user; `lease_app` cannot insert a job for another user or for a contract outside the user's department | SQL + integration |
| T18 | A user with no department sees no contracts or derived rows (unless they hold `contract:read_all`) | SQL + API |
| T19 | A user holding `contract:read_all` can read every contract and derived row, but cannot write outside their own department | SQL + API |
| T20 | An inactive user sees nothing, including when they hold `contract:read_all` | SQL + API |
| T21 | Moving a contract with `authz.move_contract` moves all derived rows (cascade verified under `FORCE` RLS) and changes who sees it on the next query; the function rejects an actor without `contract:change_department`, an inactive actor, and an unknown target department, and writes one audit row; a direct `UPDATE` of `contracts.department_id` as `lease_app` fails; moving a user to another department changes what they see on the next query | SQL + API |
| T22 | A page-count mismatch between ingestion steps A0 and A1 fails the job with status `integrity_mismatch` and loads nothing | Integration |
| T23 | `authz.resolve_login` returns `NULL` for unknown and inactive subjects and does not reveal which (same result, no distinguishing error or audit detail returned to the caller); `PUBLIC` cannot execute it | SQL |

No cross-organization tests: single organization ([ADR-0001](../adr/0001-single-organization.md)).
Cross-department isolation is covered by T5, T6, and T18–T21.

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
| OPEN-2 | Is access granted per user, per department, per portfolio/property, or a mix? | Access model, indexes | **Decided 2026-12-13:** per department; a contract in exactly one, a user in at most one; no per-contract or temporary grants — [ADR-0002](../adr/0002-department-based-access.md) |
| OPEN-3 | May any role read all contracts? Who approves that assignment? | RLS policy, RBAC | **Decided 2026-12-13:** yes, via `contract:read_all` — [ADR-0002](../adr/0002-department-based-access.md). Approval stays OPEN-15; holders OPEN-16 |
| OPEN-4 | Are chat sessions and queries retained? For how long? Can users delete them? | Chat tables, retention jobs | Open |
| OPEN-5 | Hard delete or soft delete of contracts? Retention period? Legal hold? | Deletion design | Open |
| OPEN-6 | Which personal fields must be extracted and stored? Can any be dropped or masked? | Extraction schema, column encryption, masking before hosted calls (ADR-0003) | Open |
| OPEN-7 | Does PDPL (or another regulation) apply? Is there a data residency requirement? | Hosting, retention, logging; **sending any real contract to a hosted service** (ADR-0003) | Open |
| OPEN-8 | Where are original PDFs stored — PostgreSQL, file system, object storage? | Storage authorization | Open |
| OPEN-9 | Is direct read-only reporting access required, or is the API enough? | `lease_readonly` role | Open |
| OPEN-10 | Backup retention, RPO, and RTO targets? | Backup design | Open |
| OPEN-11 | Which embedding model and dimension? Is contract text allowed to leave the network for embedding or generation? | Vector column, index, data flow | **Decided 2026-12-13:** allowed, conditional on OPEN-7 — [ADR-0003](../adr/0003-hosted-models-with-conditions.md). Model and dimension: architecture ARCH-2 |
| OPEN-12 | Hosting: on-premises, private cloud, or managed PostgreSQL? Which secrets manager? | Encryption, network, secrets | Open |
| OPEN-22 | Number of users, peak concurrent users, expected questions per user per day, and growth projection (sizes limits, instances, LLM budget) | Rate limits, API instances, language-model budget | **Decided 2026-12-13:** about 20 users, treated as the worst case for concurrent users; initial limits in [ADR-0010](../adr/0010-right-sized-scalability.md), set by configuration and reviewed after the first month of real use |
| OPEN-13 | Must every contract read be audited, or only denials and admin actions? Log retention period? | Audit volume and design | Open |
| OPEN-14 | How do users authenticate (corporate SSO / local accounts)? | `users` table, identity mapping | Open |
| OPEN-15 | Who are the administrators, and is a second approver required for granting access? | Separation of duties | Open |
| OPEN-16 | Who holds `contract:read_all`, and how is the holder list reviewed? (Linked to OPEN-15) | Role design, go-live | Open |

## 17. Risks identified

| # | Risk | Severity | Mitigation / state |
|---|---|---|---|
| R1 | Authorization scope undefined; tables designed too early would need a risky retrofit | High | Scope decided (ADR-0001, ADR-0002); tables still wait for Phase 3 of the build plan |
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
| R12 | Administrator grants themselves access to everything (for example `contract:read_all`) | Medium | Self-assignment rejected; assignment only through `authz` functions, always audited; OPEN-15, OPEN-16 |
| R13 | Chat history exposes content of contracts the user later lost access to | Low | Store chunk references; answers remain, retention per OPEN-4 |
| R14 | Malicious PDF exploits a parser or OCR library during ingestion to reach credentials or act as another user | Medium | Two-stage ingestion (architecture §4, ADR-0004): Stage A steps A0/A1/A2 sandboxed with no DB credentials and network only as specified; A0 and A1 use different PDF libraries and Stage B cross-checks the page count; Stage B validates output against a strict schema and acts only as the job's `submitted_by`. Tests T16, T17, T22. Not yet implemented |
| R15 | Wrong or stale department assignment (user or contract) exposes a department's contracts to the wrong people | Medium | Changes only through `authz` functions, audited; take effect on the next query (T21) |
| R16 | `contract:read_all` held by too many users or kept after a job change | Medium | Assignment only through `authz` functions, always audited, holder count reportable (ADR-0002); holder review OPEN-16 |
| R17 | Stage A scratch output (contract text) left on disk, readable by other jobs, or included in backups | Medium | Scratch rules in ADR-0004: per-job `0700` directory on local disk, only own job mounted, deleted after commit or within 24 h of failure, excluded from backups, never logged; disk encryption to verify (rule 14). Not yet implemented |
| R18 | Contract data (real contracts, extracted text, personal data) committed to the public repository; exposure is permanent through forks and caches and cannot be undone by deletion | High | [ADR-0005](../adr/0005-public-repository.md): CLAUDE.md rule 15; `.gitignore` PDF/notebook rules; pre-commit block hook; Gitleaks in CI (detects secrets, not Arabic contract text); synthetic-only test data; GitHub secret scanning + push protection, private vulnerability reporting, fork-PR workflow approval, and branch protection (applied on GitHub 2026-12-13 and verified read-only, ADR-0005 addendum). Human review of every PR remains the control for contract text |
