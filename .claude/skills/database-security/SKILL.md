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
| `lease_ingest` (proposed, member of `lease_ingest_rw`) | Ingestion Stage B ("load") only, acting as the job's `submitted_by` | Runs in the API process, bypasses RLS, writes RBAC or chat tables, changes `submitted_by`, is available to Stage A ("parse"), which has no DB credentials and no network |

- Grants go to NOLOGIN group roles; login roles are members.
- Revoke `PUBLIC` privileges on database, schema, and functions. Every grant is explicit.
- `lease_app` cannot write `roles`, `permissions`, `role_permissions`, `user_roles`, `contract_access`.
- `lease_app_rw` / `lease_ingest_rw` read `contract_access` only via column-level `SELECT`
  `(user_id, contract_id, access_level, expires_at)`, limited by RLS to the current user's rows.
- If something fails on privileges, fix the design. Do not widen the grant.

## Row Level Security

- Any new table holding contract-derived data: `ENABLE` + `FORCE ROW LEVEL SECURITY`, explicit
  grants, and policies per command and per group role — all in the migration that creates the table.
  A role gets a policy only for commands it is granted on that table (`lease_app_rw`, and
  `lease_ingest_rw` if adopted). The access predicate text is identical across roles.
- Child tables carry `contract_id NOT NULL` with a foreign key. Policies check `contract_access`.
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

## Secrets and network

- Secrets from environment or a secrets manager. `.env` is git-ignored; `.env.example` has placeholders.
- Never log connection strings. Separate credentials per role and per environment.
- Dev: bind to `127.0.0.1`, `scram-sha-256`, no `trust`. Prod: TLS with `verify-full`, private network.

## Migrations

- Version-controlled, reviewed, transactional where possible.
- Destructive changes need explicit human approval.
- Changes to policies, grants, or role attributes need a security review.

## Logging

- Log IDs, counts, outcome codes. Never contract text, chunk text, personal fields, questions,
  passwords, tokens, or bind parameters.

## Do not claim

Encryption at rest, TLS, or backups as "enabled" unless verified in that environment.

## Tests to add with any database change

See the T1–T17 list in `docs/security/database-security.md` §15. Run them as `lease_app`, never as
a superuser — superusers bypass RLS and make the tests meaningless.
