# Phase 3a plan — local PostgreSQL, roles, migrations, core schema, RLS, authz functions, development authentication, first scoped endpoints

| | |
|---|---|
| Status | Plan for prompt P-12. The implementation follows this document; a change to the plan is made here in the same commit as the code change |
| Scope | **Development environment only.** Nothing here is a claim about production (CLAUDE.md rule 14) |
| Sources | [database-security.md](../security/database-security.md), [rbac-authorization.md](../security/rbac-authorization.md), [ADR-0008](../adr/0008-city-based-access.md), [ADR-0010](../adr/0010-right-sized-scalability.md), [ADR-0012](../adr/0012-authentication.md) |

## 1. Development assumptions

None of these applies to production.

| Topic | Assumption in this phase |
|---|---|
| Authentication (OPEN-14, decided: ADR-0012) | Only the `DevAuthenticator` exists: choose a seeded user by name, no password. The OpenID Connect provider is a later prompt and plugs in behind the same `Authenticator` interface |
| City list (OPEN-20, decided) | Maintained by the administrator through `authz.add_city` / `authz.add_city_variant`. The development seed inserts ten large Saudi cities |
| Administrators (OPEN-15, decided) | The seed creates one administrator, "Rent manager (dev)". Roles and their permissions are seed data, not migration data: the role set is still to be confirmed with the business |
| `contract:read_all` holders (OPEN-16, open) | One seeded development reader holds it |
| Retention (OPEN-5, decided: keep, archive instead of delete) | No delete endpoint, function, or grant. Archiving itself (who may archive, how archived rows are hidden) is not built in this phase |
| Data | Synthetic only: contract numbers `SYN-…`, users `…@dev.invalid`. No contract text column exists yet |

## 2. Dependencies and images

| Item | Version | License | Use |
|---|---|---|---|
| asyncpg | locked in `requirements/runtime.txt` | Apache-2.0 | The only database driver: API, migration runner, seed, purge |
| `pgvector/pgvector:pg17` pinned by digest `sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061` | PostgreSQL 17.12, pgvector 1.0.0 (Debian 13) | PostgreSQL License (PostgreSQL and pgvector) | Local development database and CI |

Licences were read in the artefacts themselves on 2026-12-14: asyncpg 0.32.0 declares
`License-Expression: Apache-2.0` in its package metadata; the image carries
`/usr/share/doc/postgresql-17/copyright` (`License: PostgreSQL`, with the usual small
`Custom-regex`, `Tcl`, and `Custom-pg_dump` notices of the Debian package) and
`/usr/share/doc/pgvector/LICENSE` (the PostgreSQL License text). The image also contains the
Debian 13 base system under its own licences; it is used for development and CI and is not
redistributed by this project.

No ORM, no SQLAlchemy, no Alembic, no password-hashing library.

## 3. Local infrastructure

- `compose.yaml`: service `db` (image above), port `127.0.0.1:5432` only, named volume,
  healthcheck, `password_encryption = scram-sha-256`, `initdb` with `--auth-host=scram-sha-256
  --auth-local=scram-sha-256` (no `trust` line in `pg_hba.conf`; CI checks the file). Service
  `api` behind the profile `api`.
- `scripts/dev/init-env.ps1` and `scripts/dev/init-env.sh` write `.env.dev` (git-ignored) with a
  random password per login role, the superuser password, and the HMAC key. They never overwrite
  an existing file. `.env.example` lists the names with placeholders.
- `docker/postgres/initdb/10-bootstrap.sh` runs once, as the superuser, when the volume is
  created: database settings, roles (section 4), schemas, the `vector` extension (schema `ext`),
  `REVOKE ALL ON DATABASE … FROM PUBLIC`, `REVOKE CREATE ON SCHEMA public FROM PUBLIC`, default
  privileges. The superuser is used by nothing else.

Schemas (owned by `lease_db_owner`): `app` (tables), `authz` (functions), `maint` (purge
function), `migrate` (migration bookkeeping), `ext` (extensions).

## 4. Roles and grants

All roles: `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`.

| Role | Type | Purpose | Database privileges |
|---|---|---|---|
| `lease_db_owner` | `NOLOGIN` | Owns schemas, tables, migration bookkeeping | Owner. Under `FORCE` RLS it has **no** policy on any `app` table |
| `lease_migrator` | `LOGIN`, `NOINHERIT` member of `lease_db_owner` | Migration runner, development seed | `CONNECT`; works through `SET LOCAL ROLE lease_db_owner` |
| `lease_app_rw` | `NOLOGIN` | Runtime privilege set | `CONNECT`; `USAGE` on `app`, `authz`; table grants below; `EXECUTE` on the `authz` functions |
| `lease_app` | `LOGIN`, member of `lease_app_rw` | API | Nothing directly |
| `lease_authz_definer` | `NOLOGIN` | Owner of every `authz` function (`SECURITY DEFINER`) | `USAGE` on `app`, `authz`; table grants below |
| `lease_maint_definer` | `NOLOGIN` | Owner of `maint.purge_expired` | `USAGE` on `app`, `maint`; `SELECT, DELETE` on the three purge tables; `INSERT` on `audit_log` |
| `lease_maint_x` | `NOLOGIN` | Maintenance privilege set | `CONNECT`; `USAGE` on `maint`; `EXECUTE` on `maint.purge_expired` only |
| `lease_maint` | `LOGIN`, member of `lease_maint_x` | Runs the purge | Nothing directly |
| `lease_ingest_rw`, `lease_ingest` | `NOLOGIN` / `LOGIN` without a password | Loader (Phase 4) | **None.** No `CONNECT`, no schema, no table: none of this phase's tables needs them |
| `lease_fetch_x`, `lease_fetch` | `NOLOGIN` / `LOGIN` without a password | Fetcher (Phase 4) | **None**, for the same reason |

`lease_readonly` is not created (OPEN-9).

Per-role settings (`ALTER ROLE … SET`): `search_path = pg_catalog` for every login role (all
SQL is schema-qualified); `lease_app`: `statement_timeout 5s`, `lock_timeout 2s`,
`idle_in_transaction_session_timeout 10s`; `lease_maint`: `30s / 5s / 30s`; `lease_migrator`:
`statement_timeout 5min`, `lock_timeout 10s`, `idle_in_transaction_session_timeout 5min`.

Default privileges: `ALTER DEFAULT PRIVILEGES FOR ROLE lease_db_owner, lease_authz_definer,
lease_maint_definer REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` and `REVOKE USAGE ON TYPES FROM
PUBLIC`. No default grant exists; every grant is a line in a migration.

### Table grants

`S` select, `I` insert, `U` update, `D` delete. A column list means a column-level grant.
Nobody has `TRUNCATE`, `REFERENCES`, or `TRIGGER`.

| Table | `lease_app_rw` | `lease_authz_definer` | `lease_maint_definer` |
|---|---|---|---|
| `app.users` | `S (id, display_name, is_active)` | `S (id, external_subject, is_active)` | — |
| `app.roles` | — | `S` | — |
| `app.permissions` | `S (id, code)` | `S` | — |
| `app.role_permissions` | `S` | `S` | — |
| `app.user_roles` | `S (user_id, role_id)` | `S, I, D` | — |
| `app.cities` | `S (id, code, name, name_ar, is_system)` | `S, I` | — |
| `app.city_variants` | — | `S, I` | — |
| `app.user_cities` | `S (user_id, city_id)` | `S, I, D` | — |
| `app.contracts` | `S` | `S`, `U (city_id)` | — |
| `app.contract_pages` | `S` | — | — |
| `app.city_suggestions` | `S` | `S` | — |
| `app.audit_log` | `I` | `I` | `I` |
| `app.sessions` | — | `S, I, U, D` | `S, D` |
| `app.auth_failures` | — | `S, I` | `S, D` |
| `app.rate_limit_state` | `S, I, U` | — | `S, D` |
| `migrate.schema_migrations` | — | — | — |

`lease_app_rw` has no write privilege on `contracts` or `contract_pages` in this phase: no
endpoint writes them. The write policies of database-security §5.4 (city branch only) arrive
with the first write grant.

## 5. Migrations

Plain SQL files in `migrations/`, named `NNNN_name.sql`, applied in order by
`python -m lease_rag.infrastructure.migrate`.

Runner rules:

- Connects as `lease_migrator`; each file runs in **one transaction** that starts with
  `SET LOCAL ROLE lease_db_owner` and ends with the bookkeeping row. A transaction-level advisory
  lock stops two runners from working at once.
- `migrate.schema_migrations (version, name, checksum, applied_at)`: the SHA-256 of each applied
  file. If an applied file's checksum differs, or an applied version is missing from the folder,
  the runner **refuses to run**.
- Forward only: no down-migrations.
- Destructive statements (`DROP`, `TRUNCATE`, `DELETE` without `WHERE`) are rejected by a unit
  test and by the runner unless the file name ends in `.destructive.sql`; such a file needs the
  human approval of database-security §12.
- Its settings class is separate from the API's: the API process has no migrator setting.

| # | File | Content |
|---|---|---|
| 0001 | `0001_migration_bookkeeping.sql` | `migrate.schema_migrations`, RLS, owner-only policy |
| 0002 | `0002_identity_and_rbac.sql` | `users`, `roles`, `permissions` (catalogue rows), `role_permissions`, `user_roles`; indexes |
| 0003 | `0003_cities.sql` | `cities` (reserved `UNASSIGNED` row), `city_variants`, `user_cities`; indexes |
| 0004 | `0004_contracts.sql` | `contracts`, `contract_pages`, `city_suggestions`; indexes |
| 0005 | `0005_audit_sessions_rate_limits.sql` | `audit_log`, `sessions`, `auth_failures`, `rate_limit_state`; indexes |
| 0006 | `0006_grants_and_rls.sql` | Schema usage, every table grant of section 4, `ENABLE` + `FORCE` RLS and every policy of section 7 |
| 0007 | `0007_authz_functions.sql` | Every function of section 8, ownership, `EXECUTE` grants |
| 0008 | `0008_maintenance.sql` | `maint.purge_expired` |

Tables are created in 0002–0005 with RLS `ENABLE` and `FORCE` already set in the same file (so no
table ever exists without it); catalogue rows are inserted before `FORCE` is set. 0006 adds
grants and policies. The plan deviates from "policies in the creating migration" only in that
split, for reviewability: between 0002 and 0006 a table has RLS forced and **no** policy and no
grant, which is deny-all.

## 6. Tables

All primary keys are `uuid` (`gen_random_uuid()`) unless stated. All timestamps are `timestamptz`.
The reserved city has the fixed ID `00000000-0000-0000-0000-000000000001` (called `UNASSIGNED_ID`
below), so policies and constraints can name it without a lookup.

| Table | Columns | Constraints |
|---|---|---|
| `users` | `id`, `external_subject text`, `email text`, `display_name text`, `is_active boolean`, `created_at` | `UNIQUE (external_subject)`; unique index on `lower(email)`; length checks |
| `roles` | `id`, `name text`, `description text`, `is_system boolean` | `UNIQUE (name)` |
| `permissions` | `id`, `code text`, `description text` | `UNIQUE (code)`; `CHECK (code ~ '^[a-z_]+:[a-z_]+$')`. Rows equal the code catalogue `lease_rag.domain.permissions` (a test compares them) |
| `role_permissions` | `role_id`, `permission_id` | `PK (role_id, permission_id)`; FKs `ON DELETE CASCADE` |
| `user_roles` | `user_id`, `role_id`, `granted_by`, `granted_at` | `PK (user_id, role_id)`; FKs to `users` (`ON DELETE CASCADE`), `roles`, `users` (`granted_by`) |
| `cities` | `id`, `code text`, `name text`, `name_ar text`, `is_system boolean`, `created_at` | `UNIQUE (code)`, `UNIQUE (name)`, `UNIQUE (name_ar)`; `CHECK (code ~ '^[A-Z][A-Z0-9_]{1,31}$')`; `CHECK (is_system = (id = UNASSIGNED_ID))`, so exactly the reserved row is the system city |
| `city_variants` | `id`, `city_id`, `variant text`, `normalized text`, `created_at` | FK to `cities`; `UNIQUE (normalized)`; `CHECK (city_id <> UNASSIGNED_ID)` |
| `user_cities` | `user_id`, `city_id`, `granted_by`, `granted_at` | `PK (user_id, city_id)`; FKs; `CHECK (city_id <> UNASSIGNED_ID)`: the reserved city can never be granted, whatever the caller |
| `contracts` | `id`, `contract_number text`, `city_id uuid NOT NULL DEFAULT UNASSIGNED_ID`, `status text`, `renews_contract_id uuid NULL`, `effective_from date`, `effective_to date`, `created_at` | `UNIQUE (contract_number)`; `UNIQUE (id, city_id)`; FK to `cities`; self-FK; `CHECK (status IN ('active','expired','renewed','archived'))`; `CHECK (effective_to >= effective_from)`; `CHECK (renews_contract_id <> id)` |
| `contract_pages` | `id`, `contract_id`, `city_id`, `page_number int`, `text_source text`, `ocr_confidence numeric(4,3) NULL`, `created_at` | Composite FK `(contract_id, city_id)` → `contracts (id, city_id)` `ON UPDATE CASCADE ON DELETE CASCADE`; `UNIQUE (contract_id, page_number)`; `CHECK (page_number > 0)`; `CHECK (text_source IN ('text_layer_repaired','ocr'))`; confidence between 0 and 1 and only for `ocr`. **No text column yet** |
| `city_suggestions` | `id`, `contract_id`, `city_id`, `suggested_city_id`, `method text`, `source text`, `confidence numeric(4,3)`, `created_at` | Same composite FK; FK `suggested_city_id` → `cities`; `CHECK (suggested_city_id <> UNASSIGNED_ID)`; source and confidence checks. Data for the admin queue; nothing reads it to decide access |
| `audit_log` | `id bigint identity`, `occurred_at`, `actor_user_id uuid NULL`, `action text`, `outcome text`, `reason_code text NULL`, `target_type text NULL`, `target_id text NULL`, `detail jsonb NULL` | FK `actor_user_id` → `users`; `CHECK (outcome IN ('ok','denied','rejected','failed'))`. IDs, codes, and counts only |
| `sessions` | `token_hash bytea` (PK), `user_id`, `created_at`, `last_used_at`, `absolute_expires_at`, `idle_seconds int`, `idle_expires_at` | `CHECK (octet_length(token_hash) = 32)`; FK to `users`. The token itself is stored nowhere |
| `auth_failures` | `id bigint identity`, `subject_hmac bytea`, `occurred_at` | `CHECK (octet_length(subject_hmac) = 32)`. The subject is stored only as HMAC-SHA-256 under a server key that the database never sees |
| `rate_limit_state` | `user_id`, `limit_name text`, `window_start`, `request_count int`, `updated_at` | `PK (user_id, limit_name)`; FK to `users`; `CHECK (limit_name IN ('api'))`; `CHECK (request_count >= 0)` |
| `migrate.schema_migrations` | `version int` (PK), `name text`, `checksum text`, `applied_at` | — |

### Indexes

Every foreign key and every column read by an RLS predicate has an index. Primary keys and
`UNIQUE` constraints create theirs automatically.

| Index | Serves |
|---|---|
| `users` PK `(id)` | The own-row policy on `users`; the `u.id = <context>` lookups inside every city predicate |
| `users (external_subject)` unique, `users (lower(email))` unique | `authz.resolve_login`; integrity |
| `user_cities` PK `(user_id, city_id)` | **RLS branch 1** on every contract-derived row: the cities of the current user |
| `user_cities (city_id)`, `user_cities (granted_by)` | FKs; listing a city's users |
| `user_roles` PK `(user_id, role_id)` | Permission resolution per request; RLS branches 2 and 3 |
| `user_roles (role_id)`, `user_roles (granted_by)` | FKs |
| `role_permissions` PK `(role_id, permission_id)`, `role_permissions (permission_id)` | RLS branches 2 and 3; FK |
| `permissions (code)` unique | `p.code = 'contract:read_all'` in the predicates |
| `contracts (city_id)` | **RLS predicate column** on `contracts`; FK to `cities` |
| `contracts (id, city_id)` unique | Target of the composite FKs |
| `contracts (contract_number)` unique | Business key; the keyset order of the list endpoint |
| `contracts (renews_contract_id) WHERE renews_contract_id IS NOT NULL` | Self-FK; following a renewal chain |
| `contract_pages (contract_id, page_number)` unique | Pages of a contract; leads with `contract_id`, so it also serves the FK lookup by contract |
| `contract_pages (contract_id, city_id)` | Composite FK: the `ON UPDATE CASCADE` of a move updates by exactly these two columns |
| `contract_pages (city_id)` | RLS predicate column |
| `city_suggestions (contract_id, city_id)`, `(city_id)`, `(suggested_city_id)` | Composite FK; RLS predicate column; FK |
| `city_variants (city_id)`, `city_variants (normalized)` unique | FK; duplicate detection |
| `audit_log (occurred_at)`, `audit_log (actor_user_id, occurred_at)` | Investigation queries; FK |
| `sessions` PK `(token_hash)` | `authz.resolve_session` on every request |
| `sessions (user_id)`, `sessions (idle_expires_at)` | FK; the purge |
| `auth_failures (subject_hmac, occurred_at)`, `auth_failures (occurred_at)` | The lockout count; the purge |
| `rate_limit_state` PK `(user_id, limit_name)` | The own-rows policy and the per-request counter update |
| `rate_limit_state (updated_at)` | The 24-hour purge |

Not added (no query yet, db-indexing skill "no speculative indexes"): a partial index for the
unassigned queue, any index on `contracts.status`.

## 7. Row Level Security

Every table above has `ENABLE` and `FORCE ROW LEVEL SECURITY`. Policies are `PERMISSIVE`, one per
command and per role, only for commands the role is granted. No `USING (true)`, no
`WITH CHECK (true)`. A role without a policy on a table sees and writes nothing there.

**Context.** `CTX` below stands for `NULLIF(current_setting('app.user_id', true), '')::uuid`.
`NULLIF` matters: after a transaction that set the value, PostgreSQL leaves the setting as an
empty string on that connection, and `''::uuid` would raise an error instead of yielding "no
rows". The API sets it only with `SELECT set_config('app.user_id', $1, true)`.

**Predicates** (the catalog test T3 compares every policy with this list):

| Name | Expression |
|---|---|
| `OWN(col)` | `col = CTX` |
| `ACTIVE` | `EXISTS (SELECT 1 FROM app.users u WHERE u.id = CTX AND u.is_active)` |
| `HOLDS(code)` | `EXISTS (SELECT 1 FROM app.users u JOIN app.user_roles ur ON ur.user_id = u.id JOIN app.role_permissions rp ON rp.role_id = ur.role_id JOIN app.permissions p ON p.id = rp.permission_id WHERE u.id = CTX AND u.is_active AND p.code = code)` |
| `CITY_SELECT` | `city_id IN (SELECT uc.city_id FROM app.user_cities uc JOIN app.users u ON u.id = uc.user_id WHERE uc.user_id = CTX AND u.is_active)` `OR HOLDS('contract:read_all')` `OR (city_id = UNASSIGNED_ID AND HOLDS('contract:assign_city'))` |
| `VIA_AUTHZ` | `pg_has_role(session_user, 'lease_app_rw', 'MEMBER')` |
| `VIA_MAINT` | `pg_has_role(session_user, 'lease_maint_x', 'MEMBER')` |
| `VIA_OWNER` | `pg_has_role(session_user, 'lease_db_owner', 'MEMBER')` |

All subqueries are uncorrelated with the protected row. `CITY_SELECT` is the predicate of
ADR-0008 with its three branches; it is used in `SELECT` policies only.

**Why the definer roles have policies.** With `FORCE` and no `BYPASSRLS` anywhere, the owner of
a `SECURITY DEFINER` function is subject to RLS like everyone else, so it needs policies of its
own. The rows such a function may touch are decided by its code (permission check, guards);
the policy adds a second, independent condition: the **login role of the session** must belong
to the group the function set was written for. If `EXECUTE` were ever granted to another role by
mistake, the function would find no rows. `VIA_MAINT` policies also carry the expiry condition,
so the purge cannot delete a live row whatever its code says.

| Table | Role | Command | `USING` / `WITH CHECK` |
|---|---|---|---|
| `users` | `lease_app_rw` | SELECT | `OWN(id)` |
| | `lease_authz_definer` | SELECT | `VIA_AUTHZ` |
| `roles` | `lease_authz_definer` | SELECT | `VIA_AUTHZ` |
| `permissions` | `lease_app_rw` | SELECT | `id IN (SELECT rp.permission_id FROM app.role_permissions rp)` (the user's own, through the policy below) |
| | `lease_authz_definer` | SELECT | `VIA_AUTHZ` |
| `role_permissions` | `lease_app_rw` | SELECT | `role_id IN (SELECT ur.role_id FROM app.user_roles ur WHERE ur.user_id = CTX)` |
| | `lease_authz_definer` | SELECT | `VIA_AUTHZ` |
| `user_roles` | `lease_app_rw` | SELECT | `OWN(user_id)` |
| | `lease_authz_definer` | SELECT, INSERT, DELETE | `VIA_AUTHZ` |
| `cities` | `lease_app_rw` | SELECT | `ACTIVE` (the city list is reference data for any active user) |
| | `lease_authz_definer` | SELECT, INSERT | `VIA_AUTHZ`; INSERT also `NOT is_system` |
| `city_variants` | `lease_authz_definer` | SELECT, INSERT | `VIA_AUTHZ` |
| `user_cities` | `lease_app_rw` | SELECT | `OWN(user_id)` |
| | `lease_authz_definer` | SELECT, INSERT, DELETE | `VIA_AUTHZ` |
| `contracts` | `lease_app_rw` | SELECT | `CITY_SELECT` |
| | `lease_authz_definer` | SELECT | `VIA_AUTHZ` |
| | `lease_authz_definer` | UPDATE | `VIA_AUTHZ`; `WITH CHECK (VIA_AUTHZ AND city_id <> UNASSIGNED_ID)`: no path back to the reserved city |
| `contract_pages` | `lease_app_rw` | SELECT | `CITY_SELECT` |
| `city_suggestions` | `lease_app_rw` | SELECT | `CITY_SELECT` |
| | `lease_authz_definer` | SELECT | `VIA_AUTHZ` |
| `audit_log` | `lease_app_rw` | INSERT | `WITH CHECK (OWN(actor_user_id))`: the API can write an audit row only as the current user |
| | `lease_authz_definer` | INSERT | `WITH CHECK (VIA_AUTHZ)` |
| | `lease_maint_definer` | INSERT | `WITH CHECK (VIA_MAINT AND actor_user_id IS NULL)` |
| `sessions` | `lease_authz_definer` | SELECT, INSERT, UPDATE, DELETE | `VIA_AUTHZ` |
| | `lease_maint_definer` | SELECT, DELETE | `VIA_MAINT AND idle_expires_at <= now()` |
| `auth_failures` | `lease_authz_definer` | SELECT, INSERT | `VIA_AUTHZ` |
| | `lease_maint_definer` | SELECT, DELETE | `VIA_MAINT AND occurred_at < now() - interval '15 minutes'` |
| `rate_limit_state` | `lease_app_rw` | SELECT, INSERT, UPDATE | `OWN(user_id)` |
| | `lease_maint_definer` | SELECT, DELETE | `VIA_MAINT AND updated_at < now() - interval '24 hours'` |
| `migrate.schema_migrations` | `lease_db_owner` | SELECT, INSERT | `VIA_OWNER` |

Consequences: `lease_app` cannot read `sessions`, `auth_failures`, `roles`, or `city_variants`
at all; it reads only its own rows of `users`, `user_roles`, `user_cities`, and
`rate_limit_state`; it cannot update or delete an audit row. The owner role has no policy on any
`app` table: a migration that must change catalogue rows later does it with `NO FORCE` … `FORCE`
inside its one transaction, and the development seed does the same (section 10).

The composite-FK cascade of a move runs as PostgreSQL's referential action, which is not
subject to RLS; test T21 verifies that under `FORCE`.

## 8. `authz` and `maint` functions

Common to all: `SECURITY DEFINER`; owner `lease_authz_definer` (`lease_maint_definer` for the
purge); `SET search_path = pg_catalog, pg_temp`; every object schema-qualified; `EXECUTE` revoked
from `PUBLIC` and granted only to the role in the table. Functions that act for a person read
the actor from `CTX`, require an **active** actor, re-check the permission in the database, and
write exactly one audit row in the same transaction.

A refusal is a **returned code**, not an exception, so that the audit row of the refusal is
committed with the caller's transaction. Result codes: `ok`, `denied:no_actor`,
`denied:permission`, `rejected:<guard>`.

| Function | Executable by | Permission | Guards | Audit action |
|---|---|---|---|---|
| `resolve_login(p_external_subject text) → uuid` | `lease_app_rw` | — (before login) | Returns the ID of an **active** user, else `NULL`; unknown and inactive are not distinguished | `auth.login` (`ok` / `failed`), never the subject |
| `check_auth_lockout(p_subject_hmac bytea, p_max_failures int, p_window_seconds int) → int` | `lease_app_rw` | — | Seconds until the lockout ends, `0` if none. Bounds on the arguments | — (read only) |
| `record_auth_failure(p_subject_hmac bytea, p_max_failures int, p_window_seconds int) → void` | `lease_app_rw` | — | Stores HMAC and time only | `auth.lockout` when the limit is reached |
| `create_session(p_user_id uuid, p_token_hash bytea, p_absolute_seconds int, p_idle_seconds int) → boolean` | `lease_app_rw` | — | User must be active; 32-byte hash; absolute ≤ 24 h, idle ≤ absolute | `session.create` |
| `resolve_session(p_token_hash bytea) → uuid` | `lease_app_rw` | — | User ID only if the row exists, neither expiry has passed, and the user is active; else `NULL`, cases not distinguished | — |
| `touch_session(p_token_hash bytea) → void` | `lease_app_rw` | — | Moves the idle expiry forward, never past the absolute expiry; expired rows are not revived | — |
| `end_session(p_token_hash bytea) → void` | `lease_app_rw` | — | Deletes that row | `session.end` |
| `grant_role(p_user_id uuid, p_role_id uuid) → text` | `lease_app_rw` | `user:manage` | No self-grant; unknown user or role; **the actor must hold every permission of the role** | `role.grant` |
| `revoke_role(p_user_id uuid, p_role_id uuid) → text` | `lease_app_rw` | `user:manage` | Not on oneself; not if no active user would hold `user:manage` afterwards | `role.revoke` |
| `grant_city(p_user_id uuid, p_city_id uuid) → text` | `lease_app_rw` | `user:manage_cities` | No self-grant; unknown user or city; **system city** | `city.grant` |
| `revoke_city(p_user_id uuid, p_city_id uuid) → text` | `lease_app_rw` | `user:manage_cities` | Not on oneself; system city | `city.revoke` |
| `assign_contract_city(p_contract_id uuid, p_city_id uuid) → text` | `lease_app_rw` | `contract:assign_city` | Contract must be in `UNASSIGNED`; target unknown or system | `contract.assign_city`, with `confirmed` / `corrected` / `no_suggestion` |
| `move_contract(p_contract_id uuid, p_target_city_id uuid) → text` | `lease_app_rw` | `contract:change_city` | Source or target is the system city; target unknown; target equals source | `contract.move`, with both city IDs |
| `add_city(p_code text, p_name text, p_name_ar text) → text` | `lease_app_rw` | `city:manage` | Format and length; duplicate code or name; never a system city | `city.add` |
| `add_city_variant(p_city_id uuid, p_variant text) → text` | `lease_app_rw` | `city:manage` | Unknown or **system** city; empty or duplicate normalized form | `city.add_variant` |
| `maint.purge_expired() → jsonb` | `lease_maint_x` | — | Deletes expired sessions, `auth_failures` older than 15 minutes, `rate_limit_state` older than 24 hours | `maint.purge` with the three counts |

Internal helpers, executable by nobody but their owner: `authz._ctx()`, `authz._actor()`,
`authz._holds(uuid, text)`, `authz._audit(...)`, `authz._authorize(...)` (actor and permission
check, with the audit row of a denial), `authz._reject(...)` (audit row and result code of a
refused guard), `authz._check_lockout_arguments(...)`, `authz.normalize_city_name(text)`.
All of them are `SECURITY DEFINER` with the pinned `search_path` as well, so every function in
`authz` and `maint` has the same security settings (the snapshot test pins that).

An **inactive** actor is "no actor": `authz._actor()` returns `NULL` and the result is
`denied:no_actor`, whatever roles the user still holds.

Permission catalogue (codes the code checks, nothing else): `contract:read`,
`contract:read_all`, `contract:assign_city`, `contract:change_city`, `user:manage`,
`user:manage_cities`, `city:manage`.

Not in this phase: `authz.link_renewal`, `authz.request_reprocess`, user creation, archiving,
any delete.

## 9. Application layer

- `infrastructure/db.py` — the only module that holds the asyncpg pool (as `lease_app`).
  - `Database.user_transaction(user_id)` opens a transaction and runs
    `SELECT set_config('app.user_id', $1, true)` first; it yields a `UserTransaction`.
    Repositories take a `UserTransaction` by signature, so there is no unscoped query path.
  - `Database.auth_gateway()` exposes only the pre-login `authz` calls (no table access exists
    for them anyway).
  - asyncpg resets a connection when it returns to the pool (`RESET ALL` and friends).
- Authentication — `Authenticator` protocol (`services/auth.py`); `DevAuthenticator` is built
  **only** when `LEASE_ENVIRONMENT=development` **and** `LEASE_DEV_AUTH=true`. Settings
  validation refuses `LEASE_DEV_AUTH=true` in any other environment, so the process does not
  start.
- Sessions — `secrets.token_urlsafe(32)`; cookie `lease_session`, `HttpOnly`,
  `SameSite=Strict`, `Path=/api`, `Secure` unless `LEASE_SESSION_COOKIE_SECURE=false` (accepted
  only in development); the database gets the SHA-256 only. Absolute 8 h, idle 30 min, both
  settings.
- CSRF — unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`) need an `Origin` header that is in
  `LEASE_TRUSTED_ORIGINS`; otherwise `403`. With an empty list every unsafe request is refused.
- Authorization — `require_permission("…")` is the only way to get a `UserTransaction` in a
  handler. Order per request: session → transaction + context → principal (active, permissions)
  → rate limit → permission check → handler. A denial or a limit hit is audited and committed.
  `require_session()` marks the two endpoints that need a session but no permission (`/me`,
  `/auth/logout`). A test fails if any route outside the public list declares neither.
- Rate limiting — failed logins: 5 per subject in 15 minutes, then `429` with `Retry-After`
  (ADR-0010), keyed by HMAC of the subject. Authenticated requests: a per-user fixed window in
  `rate_limit_state`, `429` with `Retry-After`. Its default, 120 requests per minute, is **not**
  an ADR-0010 value (the ADR sizes only chat and login); it is a setting and a question for the
  Architect.
- Routes (the reverse proxy and the Vite dev server remove the `/api` prefix, ADR-0011):

  | Browser path | Method | Declares | Notes |
  |---|---|---|---|
  | `/api/health/live`, `/api/health/ready` | GET | public | `ready` checks the database when one is configured |
  | `/api/auth/dev-users` | GET | public, development only | The seeded names for the login screen; a static list, no database read |
  | `/api/auth/dev-login` | POST | public, development only | Body `{ "username": … }` |
  | `/api/auth/logout` | POST | session | Ends the session, clears the cookie |
  | `/api/me` | GET | session | ID, display name, cities, permissions |
  | `/api/contracts` | GET | `contract:read` | Keyset pagination, `limit` ≤ 100, opaque cursor, allow-listed fields |
  | `/api/contracts/{id}` | GET | `contract:read` | Missing, forbidden, and malformed IDs: the same `404` |

  `renews_contract_id` is not in any response: it could name a contract the user may not see.
- Development seed — `python -m lease_rag.dev.seed`, refuses unless
  `LEASE_ENVIRONMENT=development`; connects as `lease_migrator`; one transaction with
  `NO FORCE` … `FORCE` on the tables it fills; idempotent (fixed IDs, `ON CONFLICT DO NOTHING`).
  Spelling variants are **not** seeded: the normalizing function belongs to
  `lease_authz_definer` and the owner cannot execute it, so variants enter only through
  `authz.add_city_variant`, as in production.
  Content: ten cities; roles `administrator`, `reader_all`, `city_reader`; users `admin`
  ("Rent manager (dev)"), `reader` (`contract:read_all`), `city_a` (Riyadh and Jeddah),
  `city_b` (Dammam), `nocity`, `inactive` (inactive, holds `reader_all` and Riyadh); synthetic
  contracts `SYN-0001`… in Riyadh, Jeddah, Dammam, Makkah, and one `UNASSIGNED` with a suggestion.
- Purge — `python -m lease_rag.infrastructure.purge` as `lease_maint`. Scheduling it is a
  deployment matter (OPEN-12).

## 10. Frontend

Login screen listing the seeded users (when the development login exists), then: the user's name
and cities, the list of visible contracts, a logout button. Right-to-left. No user text in a URL.

## 11. Test map

Tests under `tests/db/` (marker `db`) run against the real database with the real roles —
`lease_app` for every access test, never a superuser. `python-quality` in CI starts the database
with the same compose file, migrates, seeds, and runs unit and database tests together, so the
85 % coverage threshold covers both.

How the tests are built:

- Helpers are in `tests/db/dbsupport.py`, fixtures in `tests/db/conftest.py`. Without
  `LEASE_DB_HOST` the database tests are skipped; with `LEASE_REQUIRE_DB_TESTS=1` (CI) a missing
  database is a failure, so the suite cannot be skipped silently.
- `owner` is the harness's inspection and repair tool, never the subject of an access check. It
  connects as `lease_migrator`, becomes `lease_db_owner`, and in one transaction lifts `FORCE` on
  the tables it names, runs its statement, and sets `FORCE` again (the technique of the
  development seed). It reads the audit log, backdates rows for the expiry tests, and puts the
  seeded state back after every test. No test connects as a superuser.
- `tests/db/approved_predicates.py` holds the predicates of section 7 as PostgreSQL prints them;
  `test_rls_catalog.py` pins every policy to one of them by name.

| Test | Where | What |
|---|---|---|
| T1 | `test_roles.py` | `lease_app` cannot create, alter, drop, truncate, create roles, or grant |
| T2 | `test_roles.py` | No role is superuser or `BYPASSRLS`; the login roles own nothing |
| T3 | `test_rls_catalog.py` | Every table in `app` and `migrate`: RLS enabled and forced, at least one policy, every policy equals an approved predicate of section 7, none is `true` |
| T4 | `test_rls_access.py` | No context → zero rows on every table `lease_app` can read, also on a connection that had a context before |
| T5 | `test_rls_access.py`, `test_api_contracts.py` | City A user: nothing of city B, by SQL and by API; update and delete refused |
| T8 | `test_api_contracts.py` | Forbidden, unassigned, missing, malformed ID: identical status and body |
| T9 | `test_api_contracts.py` | Forged `user_id`, role, permission, `city_id` in header, query, body: ignored |
| T10 | `test_api_contracts.py` | Injection strings in every string parameter are data |
| T11 | `test_api_auth.py` | A forced database error returns the generic body: no SQL, names, or secrets |
| T12 | `test_api_auth.py` | Pool of one connection, alternating users: no context carried over |
| T13 | `test_roles.py` | `lease_app` cannot write RBAC tables, cities, `user_cities`, `users.is_active`, `contracts.city_id`, `renews_contract_id`, cannot insert a contract, cannot update or delete audit rows |
| T14 | `test_snapshot.py` | Role attributes, memberships, grants, policies, function security settings equal `tests/db/snapshots/security.json` |
| T18 | `test_rls_access.py`, API | No city → nothing |
| T19 | `test_rls_access.py`, API | `contract:read_all`: reads everything including `UNASSIGNED`; writes nothing |
| T20 | `test_rls_access.py`, API | Inactive user with `contract:read_all` and a city: nothing; cannot log in |
| T21 | `test_authz_contracts.py` | Move through the function: derived rows follow under `FORCE`; visibility changes on the next query; refusals; one audit row; direct `UPDATE` fails; grant and revoke of a city change visibility |
| T23 | `test_authz_sessions.py` | `resolve_login`: `NULL` for unknown and inactive alike; `PUBLIC` cannot execute |
| T24 | `test_rls_access.py`, `test_authz_cities.py` | Two cities → exactly the union; revoking one removes it |
| T25 | `test_rls_access.py` | `UNASSIGNED` rows: invisible to city users; visible to `read_all` and `assign_city` holders; `NOT NULL` and FK enforced |
| T26 | `test_authz_contracts.py` | A suggestion changes nothing; `assign_contract_city` does, with all its refusals, the cascade, one audit row |
| T27 | `test_config.py`, `test_authz_contracts.py` | **Partly:** automatic assignment is off by default and no code applies a suggestion. The enabled path does not exist yet (no extraction) and is tested when it is built |
| T34 | `test_authz_cities.py` | `user_cities` only through the functions; refusals; audit; direct write fails |
| T35 | `test_authz_cities.py` | The reserved city cannot be granted, referenced by `user_cities`, or used as a move source or target |
| T43 | `test_authz_sessions.py`, API | Only the hash is stored; `lease_app` cannot select the table; raw token in no table and no log |
| T44 | `test_authz_sessions.py` | Absolute and idle expiry → `NULL`; purge removes expired rows |
| T45 | `test_rate_limit.py` | Columns of `rate_limit_state`; own rows only; purge after 24 h |
| Extra | `tests/unit/test_config.py` | Development login refused outside development |
| Extra | `test_api_auth.py` | CSRF `Origin` check; cookie attributes; logout; login lockout `429` |
| Extra | `test_rate_limit.py` | `429` with `Retry-After`, keyed by user, shared by two application instances (T41 in part) |
| Extra | `tests/unit/test_access_declarations.py` | Every route declares a permission or is on the public list; no development login route outside development; cookie is `Secure` by default; the seed refuses to run outside development |
| Extra | `test_jobs.py` | Migration runner on the real database (up to date, changed or missing file refused, runtime role cannot run it), repeatable seed, purge job |
| Extra | `test_authz_cities.py` | `add_city`, `add_city_variant` (OPEN-20), role grant and revoke guards |
| Extra | `tests/unit/test_migrations.py` | Destructive statements rejected; checksum change refused |

## 12. Query plan

`EXPLAIN (ANALYZE, BUFFERS, SETTINGS)` of the contracts list query (`_LIST_CONTRACTS` in
`infrastructure/repositories.py`, first page, `LIMIT 21`), run as `lease_app` with the context of
the development user who holds two cities, on the seeded data (9 contracts) —
PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1), local development container, 2026-12-14.

```text
Limit  (cost=152.18..170.64 rows=21 width=200) (actual time=0.159..0.426 rows=5 loops=1)
  Buffers: shared hit=33
  InitPlan 5
    ->  Nested Loop  (cost=37.44..65.66 rows=1 width=0) (actual time=0.159..0.161 rows=0 loops=1)
          Buffers: shared hit=7
          ->  Index Scan using permissions_code_key on permissions p  (cost=32.99..41.01 rows=1 width=16) (actual time=0.159..0.160 rows=0 loops=1)
                Index Cond: (code = 'contract:read_all'::text)
                Filter: (ANY (id = (hashed SubPlan 4).col1))
                Rows Removed by Filter: 1
                Buffers: shared hit=7
                SubPlan 4
                  ->  Seq Scan on role_permissions rp  (cost=4.14..31.14 rows=680 width=16) (actual time=0.080..0.081 rows=1 loops=1)
                        Filter: (ANY (role_id = (hashed SubPlan 3).col1))
                        Rows Removed by Filter: 8
                        Buffers: shared hit=5
                        SubPlan 3
                          ->  Seq Scan on user_roles ur_1  (cost=0.00..4.13 rows=1 width=16) (actual time=0.037..0.040 rows=1 loops=1)
                                Filter: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                                Rows Removed by Filter: 5
                                Buffers: shared hit=4
          ->  Nested Loop  (cost=4.45..24.65 rows=1 width=16) (never executed)
                ->  Nested Loop  (cost=0.16..12.32 rows=1 width=16) (never executed)
                      ->  Index Scan using users_pkey on users u_1  (cost=0.16..8.18 rows=1 width=16) (never executed)
                            Index Cond: (id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                            Filter: is_active
                      ->  Seq Scan on user_roles ur_2  (cost=0.00..4.13 rows=1 width=32) (never executed)
                            Filter: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                ->  Index Only Scan using role_permissions_pkey on role_permissions rp_1  (cost=4.29..12.31 rows=1 width=32) (never executed)
                      Index Cond: ((role_id = ur_2.role_id) AND (permission_id = p.id))
                      Filter: (ANY (role_id = (hashed SubPlan 2).col1))
                      Heap Fetches: 0
                      SubPlan 2
                        ->  Seq Scan on user_roles ur  (cost=0.00..4.13 rows=1 width=16) (never executed)
                              Filter: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
  InitPlan 9
    ->  Nested Loop  (cost=37.44..65.66 rows=1 width=0) (actual time=0.081..0.082 rows=0 loops=1)
          Buffers: shared hit=7
          ->  Index Scan using permissions_code_key on permissions p_1  (cost=32.99..41.01 rows=1 width=16) (actual time=0.080..0.081 rows=0 loops=1)
                Index Cond: (code = 'contract:assign_city'::text)
                Filter: (ANY (id = (hashed SubPlan 8).col1))
                Rows Removed by Filter: 1
                Buffers: shared hit=7
                SubPlan 8
                  ->  Seq Scan on role_permissions rp_2  (cost=4.14..31.14 rows=680 width=16) (actual time=0.028..0.028 rows=1 loops=1)
                        Filter: (ANY (role_id = (hashed SubPlan 7).col1))
                        Rows Removed by Filter: 8
                        Buffers: shared hit=5
                        SubPlan 7
                          ->  Seq Scan on user_roles ur_4  (cost=0.00..4.13 rows=1 width=16) (actual time=0.007..0.010 rows=1 loops=1)
                                Filter: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                                Rows Removed by Filter: 5
                                Buffers: shared hit=4
          ->  Nested Loop  (cost=4.45..24.65 rows=1 width=16) (never executed)
                ->  Nested Loop  (cost=0.16..12.32 rows=1 width=16) (never executed)
                      ->  Index Scan using users_pkey on users u_2  (cost=0.16..8.18 rows=1 width=16) (never executed)
                            Index Cond: (id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                            Filter: is_active
                      ->  Seq Scan on user_roles ur_5  (cost=0.00..4.13 rows=1 width=32) (never executed)
                            Filter: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                ->  Index Only Scan using role_permissions_pkey on role_permissions rp_3  (cost=4.29..12.31 rows=1 width=32) (never executed)
                      Index Cond: ((role_id = ur_5.role_id) AND (permission_id = p_1.id))
                      Filter: (ANY (role_id = (hashed SubPlan 6).col1))
                      Heap Fetches: 0
                      SubPlan 6
                        ->  Seq Scan on user_roles ur_3  (cost=0.00..4.13 rows=1 width=16) (never executed)
                              Filter: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
  InitPlan 10
    ->  Index Scan using users_pkey on users u_3  (cost=0.16..8.18 rows=1 width=0) (actual time=0.015..0.015 rows=1 loops=1)
          Index Cond: (id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
          Filter: is_active
          Buffers: shared hit=2
  ->  Nested Loop  (cost=12.68..184.11 rows=195 width=200) (actual time=0.157..0.419 rows=5 loops=1)
        Buffers: shared hit=33
        ->  Index Scan using contracts_contract_number_key on contracts c  (cost=12.53..70.93 rows=390 width=104) (actual time=0.118..0.369 rows=5 loops=1)
              Filter: ((ANY (city_id = (hashed SubPlan 1).col1)) OR (InitPlan 5).col1 OR ((city_id = '00000000-0000-0000-0000-000000000001'::uuid) AND (InitPlan 9).col1))
              Rows Removed by Filter: 4
              Buffers: shared hit=21
              SubPlan 1
                ->  Nested Loop  (cost=0.30..12.37 rows=2 width=16) (actual time=0.069..0.072 rows=2 loops=1)
                      Buffers: shared hit=4
                      ->  Index Scan using users_pkey on users u  (cost=0.16..8.18 rows=1 width=16) (actual time=0.022..0.023 rows=1 loops=1)
                            Index Cond: (id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                            Filter: is_active
                            Buffers: shared hit=2
                      ->  Index Only Scan using user_cities_pkey on user_cities uc  (cost=0.14..4.17 rows=2 width=32) (actual time=0.043..0.044 rows=2 loops=1)
                            Index Cond: (user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)
                            Heap Fetches: 0
                            Buffers: shared hit=2
        ->  Index Scan using cities_pkey on cities ci  (cost=0.15..0.29 rows=1 width=112) (actual time=0.009..0.009 rows=1 loops=5)
              Index Cond: (id = c.city_id)
              Filter: (InitPlan 10).col1
              Buffers: shared hit=12
Settings: search_path = 'pg_catalog'
Planning:
  Buffers: shared hit=575
Planning Time: 3.898 ms
Execution Time: 1.245 ms
```

What it shows:

- **Order and paging** come from `contracts_contract_number_key` (the unique index on
  `contract_number`): an index scan in key order that stops at the limit. No sort.
- **The policy is a filter on that scan**, and its sub-selects run **once per query**, not once
  per row: the user's cities are one hashed sub-plan (`users_pkey`, then an index-only scan of
  `user_cities_pkey`), and the two permission checks (`contract:read_all`,
  `contract:assign_city`) are init-plans evaluated once.
- **The join to `cities`** is by primary key, once per returned row.
- `contracts_city_id_idx` is not used here, and should not be: with nine rows, and with a query
  ordered by number, walking the number index and filtering is cheaper. It is kept because it is
  the foreign-key index (rule 13) and the access path for "contracts of one city".
- The sequential scans on `user_roles` and `role_permissions` are over 6 and 9 rows. Both tables
  have the indexes of section 6; the planner will use them when the tables are larger.
- Planning (3.9 ms, cold catalogue cache) costs more than execution (1.2 ms). Nothing in this
  plan says anything about 1,000 contracts: the numbers must be measured again on the loaded
  database before any index is added or removed (db-indexing skill).

The single-contract query uses `contracts_id_city_id_key` for the ID and the same once-per-query
policy sub-plans; its page count scans `contract_pages` sequentially (21 rows) — to be looked at
again with real page counts, where `contract_pages_contract_city_idx` is the expected path.
