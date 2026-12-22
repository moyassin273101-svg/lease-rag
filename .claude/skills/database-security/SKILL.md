---
name: database-security
description: PostgreSQL and pgvector security rules for Lease-RAG. Read before touching database roles, grants, RLS policies, migrations, connection handling, secrets, backups, logging, or vector retrieval queries.
---

# Database security

Full design and rationale: `docs/security/database-security.md`. This file is the working checklist.

## Roles

| Role | Use | Never |
|---|---|---|
| `lease_db_owner` (NOLOGIN) | Owns objects | Connects, appears in config |
| `lease_migrator` (LOGIN) | Runs reviewed migrations via `SET ROLE lease_db_owner` | Available to the API process |
| `lease_app` (LOGIN, member of `lease_app_rw`) | FastAPI runtime | Owns tables, has `BYPASSRLS`, `SUPERUSER`, `CREATE`, DDL |
| `lease_readonly` | Approved reporting, only if confirmed | Bypasses RLS |
| `lease_ingest` (proposed, member of `lease_ingest_rw`) | Loader: ingestion Stage B ("load"), acting as the service principal under the job-scoped RLS branch (ADR-0007) | Runs in the API process, bypasses RLS, writes RBAC or chat tables, creates jobs or changes a job's `submitted_by` / `contract_id`, holds a Graph credential, has internet egress, is available to Stage A (A0 validate, A1 parse/render, A2 OCR), which has no DB credentials |
| `lease_fetch` (proposed, member of `lease_fetch_x`) | Fetcher: talks to Microsoft Graph; may only `EXECUTE` `ingest.enqueue_document(...)` | Has any table privilege, reaches anything but Microsoft Graph and the database, holds the `lease_ingest` credential |

- Grants go to NOLOGIN group roles; login roles are members.
- Revoke `PUBLIC` privileges on database, schema, and functions. Every grant is explicit.
- `lease_app` cannot write `roles`, `permissions`, `role_permissions`, `user_roles`, `cities`,
  `user_cities`, `users.is_active`, `contracts.city_id`, or `contracts.renews_contract_id`.
  Changes go through the `authz` functions (`grant_city`, `revoke_city`, `assign_contract_city`,
  `move_contract`, `link_renewal`).
- `lease_app_rw` / `lease_ingest_rw` get column-level `SELECT` only on the access-lookup columns:
  `users (id, is_active)`, `user_cities (user_id, city_id)`, `user_roles (user_id, role_id)`,
  `role_permissions (role_id, permission_id)`, `permissions (id, code)`. RLS on `users`,
  `user_cities`, and `user_roles`: own rows only.
- `contract_access` is not part of v1 (superseded by ADR-0002). Departments are not part of the
  access model (superseded by ADR-0008).
- The service principal (for example `svc_sync`) is a `users` row with ingestion permissions only
  (for example `contract:ingest`): no `contract:read_all`, no cities, no chat tables, no
  interactive login. Its access is job-scoped: only while an open, claimed job exists for the contract.
- If something fails on privileges, fix the design. Do not widen the grant.

## Row Level Security

- Any new table holding contract-derived data: `ENABLE` + `FORCE ROW LEVEL SECURITY`, explicit
  grants, and policies per command and per group role — all in the migration that creates the table.
  A role gets a policy only for commands it is granted on that table (`lease_app_rw`, and
  `lease_ingest_rw` if adopted). `lease_app_rw` uses the city predicate; `lease_ingest_rw` uses only
  the job-scoped branch: the actor holds `contract:ingest` and an open, claimed job exists for the
  row's contract. Jobs are created only by `ingest.enqueue_document` and `authz.request_reprocess`.
- Child tables carry `contract_id` and `city_id` (`NOT NULL`), with a composite foreign key
  `(contract_id, city_id)` → `contracts (id, city_id)` `ON UPDATE CASCADE`. `city_id` is never
  `NULL`: an unassigned contract references the reserved system city `UNASSIGNED`, and the first
  assignment is an ordinary move through the cascade.
- City predicate (`docs/security/database-security.md` §5.4, ADR-0008): row's `city_id` is `IN`
  the current active user's cities (`user_cities`), **or** (in `SELECT` policies only) the current
  active user holds `contract:read_all`, **or** (in `SELECT` policies only) the row is in the reserved
  `UNASSIGNED` city and the user holds `contract:assign_city`. Subqueries uncorrelated; confirm with `EXPLAIN`.
  Write policies use the city branch only.
- A new contract is in the reserved `UNASSIGNED` city, which can never be granted
  (`authz.grant_city` rejects system cities). A city suggestion is data, never applied without
  `authz.assign_contract_city`. Automatic assignment is disabled by configuration and may only
  move `UNASSIGNED` → city, never city → city (ADR-0008). Never take a city from a path or from the client.
- Renewals (ADR-0006): `contracts.renews_contract_id`, written only by `authz.link_renewal`. RLS
  applies to each contract of a chain on its own.
- No catch-all policy: never `USING (true)` or `WITH CHECK (true)`.
- Context per request, inside one transaction:
  `SELECT set_config('app.user_id', $1, true)` — value from the authenticated session only.
- Read it with `current_setting('app.user_id', true)`. Unset means no rows.
- No session-level `SET`. No roles or permissions passed as settings.
- Views: `security_invoker = true`. `SECURITY DEFINER` functions: pinned `search_path`, NOLOGIN
  owner, `EXECUTE` revoked from `PUBLIC`.

## Queries

- Parameterized only. Dynamic identifiers come from an allow-list.
- Explicit `LIMIT` with a server maximum; maximum `k` for vector search.
- Timeouts set on the role: `statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`.
- Catch database errors at the API boundary. Return a generic message and a correlation ID.

## Vector retrieval

- Embeddings are confidential. Same RLS policy as chunks and contracts.
- Similarity ranks results; it never authorizes them.
- If filtered ANN returns too few rows, use iterative scan or exact search. Never drop the filter.
- The retrieval service re-checks access before building the prompt.

## LLM

- No credentials, no SQL execution. Fixed, validated tools running in the user's context.
- Tool arguments and retrieved contract text are untrusted input.
- Hosted LLM / embedding / OCR allowed per ADR-0003, but **no real contract is sent before written
  legal confirmation (OPEN-7)**. Send only the chunks/pages needed; keys only from env/secrets manager.

## Ingestion (ADR-0004, ADR-0007, ADR-0009)

- Stage A (A0 validate, A1 parse/render, A2 OCR) holds no DB credentials. A0/A1: no network.
  A2: no network with local OCR; egress only to the approved endpoint with hosted OCR.
- Stage B fails the job with `integrity_mismatch` and loads nothing if A0's page count differs from
  the pages produced by A1/A2.
- Source: folder sync through Microsoft Graph, read-only on one library. The sync never writes
  to or deletes from the source and never deletes contract data: a deleted source file only sets
  `source_missing`; changed content adds a document version. A known content hash is ignored.
- Text: repaired text layer first; local Tesseract only for pages failing the classification rule
  or the reading-order gate. Store each page's text source; fields from OCR pages are flagged
  **unverified**.
- Scratch: per-job `0700` directory on local disk, own job mounted only, deleted after commit (or
  within 24 h of failure), excluded from backups, never logged.

## Secrets and network

- Secrets from environment or a secrets manager. `.env` is git-ignored; `.env.example` has placeholders.
- Never log connection strings. Separate credentials per role and per environment.
- Dev: bind to `127.0.0.1`, `scram-sha-256`, no `trust`. Prod: TLS with `verify-full`, private network.

## Migrations

- Version-controlled, reviewed, transactional where possible.
- Destructive changes need explicit human approval.
- **A migration that exists on `main` is never edited, renamed or deleted** (F-136). A database
  that applied it keeps the old version, and the migrator refuses the changed checksum. Fix or
  change the schema with a new migration. CI (`docs-check`) fails a pull request that touches an
  existing file under `migrations/` (`scripts/ci/check_migrations_immutable.py`).
- Changes to policies, grants, or role attributes need a security review.

## Logging

- Log IDs, counts, outcome codes. Never contract text, chunk text, personal fields, questions,
  passwords, tokens, or bind parameters.

## Do not claim

Encryption at rest, TLS, or backups as "enabled" unless verified in that environment.

## Tests to add with any database change

See the T1–T45 list in `docs/security/database-security.md` §15. Run them as `lease_app`, never as
a superuser — superusers bypass RLS and make the tests meaningless.
