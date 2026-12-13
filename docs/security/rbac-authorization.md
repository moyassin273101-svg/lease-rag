# Lease-RAG — RBAC and Department-Based Authorization

| | |
|---|---|
| Status | **Proposed** — design only. No tables, migrations, or authorization code exist. Access model decided in [ADR-0002](../adr/0002-department-based-access.md) |
| Companion | [database-security.md](database-security.md) — roles, RLS mechanics, vector security, indexing |

Role names, permission codes, and table shapes below are proposals. They are not final.
**[OPEN-n]** references point to [database-security.md §16](database-security.md#16-open-business-decisions).

---

## 1. Two separate questions

| Question | Answered by | Example |
|---|---|---|
| **What** may this user do? | RBAC: user → roles → permissions | "May upload contracts", "may manage users" |
| **Which contracts** may they do it to? | Department membership: the user's department equals the contract's department, or the user holds `contract:read_all` (read only) | "All contracts of department X" |

Both must pass. A permission without department membership (or `contract:read_all`) gives access
to nothing. Department membership without the permission does not allow the operation.

Five concerns are kept in separate modules, so that none of them can quietly do another's job:

| Concern | Responsibility |
|---|---|
| Authentication | Proves who the user is. Produces an internal `user_id`. Method undecided **[OPEN-14]** |
| Authorization | Decides allow/deny for an operation on a resource |
| Role management | Assigning roles to users |
| Permission management | Defining permissions and attaching them to roles |
| Department management | Assigning users to a department; moving contracts between departments |

## 2. Proposed entities

Illustrative. Column lists show the security-relevant fields only.

| Table | Key columns | Constraints | Indexes |
|---|---|---|---|
| `departments` | `id uuid PK`, `name` | `UNIQUE (name)` | PK, unique |
| `users` | `id uuid PK`, `external_subject`, `email`, `department_id FK departments NULL`, `is_active`, `created_at` | `UNIQUE (external_subject)`, `UNIQUE (lower(email))` | PK, unique indexes, `(department_id)` |
| `roles` | `id uuid PK`, `name`, `description`, `is_system` | `UNIQUE (name)` | PK, unique |
| `permissions` | `id uuid PK`, `code`, `description` | `UNIQUE (code)`, `CHECK` on code format (`resource:action`) | PK, unique |
| `user_roles` | `user_id FK`, `role_id FK`, `granted_by FK users`, `granted_at` | `PK (user_id, role_id)`, FKs `ON DELETE CASCADE` from user and role | PK, `(role_id)` |
| `role_permissions` | `role_id FK`, `permission_id FK` | `PK (role_id, permission_id)` | PK, `(permission_id)` |
| `contracts` | `id uuid PK`, `contract_number`, `department_id FK departments NOT NULL`, `status`, `created_by FK users`, `created_at`, `deleted_at?` | `UNIQUE (contract_number)` (whole database, [ADR-0001](../adr/0001-single-organization.md)), `UNIQUE (id, department_id)` | PK, unique, `(department_id)`, partial on live rows |

Every contract-derived child table (documents, pages, fields, chunks, embeddings, extraction runs)
carries `contract_id` **and** `department_id` with a composite foreign key
`(contract_id, department_id)` → `contracts (id, department_id)` `ON UPDATE CASCADE`. See
[database-security.md §3](database-security.md#3-authorization-and-isolation-model).

Notes:

- Primary keys are UUIDs. This avoids enumeration but is **not** an access control.
- `contract_number` and `department_id` are identifiers. Neither is ever used as proof of access.
- No `organization_id` column: single organization ([ADR-0001](../adr/0001-single-organization.md)).
- Superseded by ADR-0002: the per-contract grant table `contract_access` (with `access_level` and
  `expires_at`) is removed from the v1 design.

### Example permission codes (not final)

`contract:read`, `contract:upload`, `contract:delete`, `contract:read_all`,
`contract:change_department`, `chat:query`, `user:manage`, `role:manage`, `audit:read`.

(`contract:grant_access` was removed with per-contract grants — superseded by ADR-0002.)

Possible starting roles — to be confirmed with the business: administrator, contract manager,
reader, auditor. The code must work unchanged if these are renamed or split.

## 3. How users receive roles

1. A user record is created on first successful authentication or by an administrator, in both
   cases through an `authz` function (section 7) **[OPEN-14]**.
   A new user has **no roles and no department**, so they see nothing.
2. An actor holding `user:manage` assigns a role through the role-management API.
3. The service verifies the actor's permission, writes `user_roles` with `granted_by` through the
   `authz` functions, and records an audit event.
4. Guards:
   - A user cannot assign a role to themselves.
   - An actor cannot assign a role carrying permissions the actor does not hold.
   - The last holder of the administrator role cannot be removed.
   - Whether a second approver is required is open **[OPEN-15]**.

## 4. How roles receive permissions

- The permission catalogue is defined in code and seeded by migration. Permissions are not created
  at runtime, so every permission code that exists is one the code actually checks.
- `role_permissions` rows are changed only by an actor holding `role:manage`, through the
  permission-management API, with an audit event.
- System roles (`is_system = true`) cannot be deleted or stripped of permissions through the API.
- A user's effective permissions are the union of the permissions of their roles. There are no
  deny rules; absence means deny.

## 5. How department access works

Decided in [ADR-0002](../adr/0002-department-based-access.md).

1. **Users.** An actor holding `user:manage` sets a user's department (at most one) through an
   `authz` function, with an audit event. A user cannot change their own department. Without a
   department, a user sees no contracts unless they hold `contract:read_all`.
2. **Contracts.** A contract belongs to exactly one department. On upload it is created in the
   uploader's department; the `INSERT` policy's `WITH CHECK` rejects any other department.
3. **Moving a contract.** Only through `authz.move_contract(contract_id, target_department_id)`
   (section 6), which checks `contract:change_department` for the actor and writes the audit row.
   `ON UPDATE CASCADE` moves all derived rows in the same transaction. The move takes effect on the
   next query, including vector search.
4. **Deactivation.** An inactive user sees nothing, whatever their department or permissions.
5. **`contract:read_all`** lets an active user read every contract and its derived data. It never
   allows writes. It is high-risk: assigned only through the `authz` functions, every assignment
   and removal audited, holder count reportable. Second approver: **[OPEN-15]**. Holders and their
   review: **[OPEN-16]**.
6. **Per-contract and temporary grants** are not part of v1 (superseded by ADR-0002). The earlier
   grant procedure (grant row, `manage` level, expiry) was removed. Adding them needs a new ADR.

## 6. Who can change authorization data

The runtime database role (`lease_app`) has **no** `INSERT`, `UPDATE`, or `DELETE` privilege on
`roles`, `permissions`, `role_permissions`, `user_roles`, `departments`, `users.department_id`,
`users.is_active`, or `contracts.department_id` (a contract gets its department on insert, checked
by `WITH CHECK`).

Proposed mechanism: a small set of `SECURITY DEFINER` functions (for example `authz.grant_role`,
`authz.set_user_department`, `authz.move_contract`), owned by a `NOLOGIN` role, with pinned
`search_path` and `EXECUTE` granted only to `lease_app_rw`. Each function:

- reads the actor from the transaction context,
- re-checks the actor's permission inside the database,
- applies the guards in sections 3 and 5,
- writes the change and the audit row together.

**`authz.move_contract(contract_id, target_department_id)`** (decided P-04, F-08) is the **only**
way to move a contract between departments:

- `SECURITY DEFINER`, `NOLOGIN` owner, pinned `search_path`, `EXECUTE` only to `lease_app_rw`.
- Checks that the actor (from the transaction context) holds `contract:change_department`.
- Rejects an inactive actor and an unknown target department.
- Performs the move; derived rows follow through the composite foreign key `ON UPDATE CASCADE`.
- Writes the audit row in the same transaction.

`lease_app` has no `UPDATE` privilege on `contracts.department_id`, and the `UPDATE` policy's
`WITH CHECK` blocks writing a row into another department as well. Who holds `contract:change_department` is **[OPEN-15]**.

`authz.resolve_login` (section 7) belongs to the same set.

Result: even a bug or injection in the API layer cannot change a role, a department membership,
or a contract's department with plain SQL. The alternative (a separate admin service with its own
database role) is equally acceptable and will be chosen at implementation.

## 7. API authorization flow

For every protected request, in this order (decided P-04, finding F-06):

1. **Authenticate.** Verify the session or token server-side. `user_id` comes from the server-side
   session only.
2. **Open one transaction and set context** with `set_config('app.user_id', <user_id>, true)`.
3. **Load the user's active status and permissions** inside that transaction. RLS limits `users`
   and `user_roles` to the user's own rows, which is why the context comes first. A short-lived
   cache is allowed; it must be invalidated on any role, permission, or department change.
4. **Check the operation permission** declared on the endpoint, for example
   `require_permission("contract:read")`. An inactive user is denied. Endpoints without a declared
   permission fail a CI check.
5. **Fetch the resource through the scoped data layer.** RLS filters the rows by department.
6. **No row → 404.** The response is identical for "does not exist" and "not yours".
7. **Record** denials and sensitive operations in the audit log, with IDs only.

The permission check (step 4) still happens **before any resource query** (step 5). Steps 2–3 read
only the user's own authorization rows.

### Login

At login the internal `user_id` is not yet known, so the own-rows RLS on `users` would hide the
row. The mapping from identity-provider subject to user goes through one function:

`authz.resolve_login(external_subject text) RETURNS uuid`

- `SECURITY DEFINER`, owned by a `NOLOGIN` role, pinned `search_path`; `EXECUTE` revoked from
  `PUBLIC` and granted only to `lease_app_rw`.
- Returns the `user_id` only for an **active** user; otherwise `NULL`. It does not distinguish an
  unknown subject from an inactive user.
- Every call is audited, without the subject value in plain text.

First-login user creation also goes through an `authz` function; its rules stay under **[OPEN-14]**.

Rules:

- Authorization is expressed as permission checks, never as `if user.role == "admin"`. Role names
  appear only in seed data and admin screens.
- The frontend may hide buttons, but that is presentation. Every decision is re-made on the server.
- Roles, permissions, user IDs, department IDs, and scope sent by the client are ignored. Only the
  contract ID is taken from the request, and only as a lookup key that must pass steps 3–6.
- Permission checks live in one module (dependency / decorator), not scattered through handlers.

## 8. PostgreSQL RLS enforcement

Mechanics are specified in [database-security.md §5](database-security.md#5-row-level-security). In short:

- RLS is enabled and forced on contracts and every derived table.
- `SELECT` policies allow a row when the current active user's department equals the row's
  `department_id`, or the current active user holds `contract:read_all`. Write policies use the
  department branch only.
- The runtime role has no `BYPASSRLS` and owns no tables.
- Context is transaction-local, so pooled connections do not carry it between requests.
- No context means no rows.
- The database resolves department and permissions from its own tables. The application does not
  tell the database what the user is allowed to do; it only says who the user is.

`users`, `user_roles`, and `chat_sessions` are themselves RLS-protected: a user sees their own
rows; administrative listing goes through permission-checked functions. The runtime (and, if
adopted, ingestion) group role reads only the access-lookup columns — `users (id, department_id,
is_active)`, `user_roles (user_id, role_id)`, `role_permissions (role_id, permission_id)`,
`permissions (id, code)` — through column-level `SELECT`
([database-security.md §5.4](database-security.md#54-policy-shape)).

Superseded by ADR-0002: the column-level `SELECT` on `contract_access` and its own-rows policy (P-02 D-3).

## 9. Vector retrieval

- Chunks and embeddings carry `contract_id` and `department_id` and use the same policy as
  contracts, so similarity search runs only over rows the user may see.
- The retrieval service runs inside the user's transaction context. It has no privileged path.
- The retrieval service re-verifies returned chunk → contract → department access before building
  the prompt.
- The LLM receives only authorized chunks. It cannot request chunks by ID outside the scoped tools.
- Citations returned to the user are re-checked when chat history is read later (the contract may
  have moved department since).

Details: [database-security.md §9](database-security.md#9-vector-retrieval-security-pgvector).

## 10. Preventing IDOR / BOLA

| Rule | Detail |
|---|---|
| Every object lookup is scoped | No `get_by_id(id)` in the data layer without user context. Repositories require it by signature |
| Same response for missing and forbidden | `404` in both cases, same body, comparable timing. No "exists but forbidden" signal |
| Child objects are checked through their parent | Chunk, page, field, document file, chat message: access derives from the contract's department or the owning user, not from knowing the child ID |
| Identifiers are not credentials | UUIDs, contract numbers, department IDs, file names, and chunk IDs grant nothing |
| Lists and search are filtered | Including counts, facets, autocomplete, and "similar contracts" |
| Bulk operations check every item | One unauthorized ID fails or is silently excluded, consistently |
| File downloads use the same check | No direct or guessable storage URLs. Signed URLs, if used, are short-lived and issued after the check |
| Write paths check the target too | Moving or linking a record to another contract or department requires the matching permission and access to both |
| Exports and background jobs carry the requesting user | A job never runs with broader access than the user who started it |

## 11. Preventing privilege escalation

- New users start with nothing: no roles, no department.
- Self-assignment of roles, of a department, and of `contract:read_all` is rejected in the service
  and in the database functions.
- An actor cannot grant permissions they do not hold.
- Mass assignment is blocked: request schemas list allowed fields explicitly, so fields like
  `role`, `is_admin`, `user_id`, `department_id`, `granted_by` cannot be set from input.
- Permission caches are invalidated on change; deactivating a user or changing their department
  takes effect on the next request.
- The runtime database role cannot write authorization data directly (section 6).
- All changes to roles, permissions, department membership, and contract departments are audited
  with actor and target.

## 12. Authorization events logged

Logged: role assigned/removed, permission attached/detached, user department set/changed/cleared,
contract moved between departments, `contract:read_all` assigned/removed (always), denied requests
(user, permission, resource ID, reason code), administrator actions, authentication failures.

Not logged: contract text, chunk text, extracted fields, question text, tokens, passwords.

## 13. How authorization is tested

| Area | Tests |
|---|---|
| Permission matrix | Each endpoint × each role: allowed or denied as specified. Generated from the endpoint declarations so new endpoints are covered automatically |
| Undeclared endpoints | CI fails if a route has no permission declaration and is not on the public allow-list |
| IDOR / BOLA | A user in department A requests every object type of department B by ID and by contract number: `404`, identical to a non-existent ID |
| Child objects | Chunk, page, field, file, chat message fetched directly by ID across departments and users |
| RLS at SQL level | As `lease_app` with a department-A user's context: zero rows from department B in every protected table; zero rows with no context, with no department, and for an inactive user |
| `contract:read_all` | Holder reads all departments; cannot write outside own department; inactive holder sees nothing |
| Vector retrieval | A query that semantically matches a department-B contract returns nothing from it for a department-A user, at SQL level and through the retrieval service |
| Moves | Contract moved (only via `authz.move_contract`) or user moved → the next request reflects it, including retrieval and cached permissions; a move without `contract:change_department`, by an inactive actor, or to an unknown department is rejected |
| Login | `authz.resolve_login` returns `NULL` for unknown and inactive subjects and does not reveal which |
| Escalation | Self-role-assignment, self-department-assignment, self-assigning `contract:read_all`, granting a higher role than held, mass-assignment payloads, removing the last administrator |
| Client-supplied identity | Forged `user_id`, role, permission, or `department_id` in body, query, and headers is ignored |
| Pool isolation | Alternating users on a single pooled connection never see each other's rows |
| Audit | Each denial and each authorization change produces exactly one audit row with no contract content |

SQL-level tests T1–T23 are listed in [database-security.md §15](database-security.md#15-security-testing).
Tests run against a real PostgreSQL instance with the real roles, not against a superuser
connection and not against mocks, because superusers bypass RLS and would make every test pass.

## 14. Authorization decisions

Decided 2026-12-13: OPEN-1 (single organization, [ADR-0001](../adr/0001-single-organization.md)),
OPEN-2 (per department) and OPEN-3 (`contract:read_all` exists)
([ADR-0002](../adr/0002-department-based-access.md)).

Still open (see [database-security.md §16](database-security.md#16-open-business-decisions)):
OPEN-14 (authentication method), OPEN-15 (administrators and second approver), OPEN-16 (who holds
`contract:read_all` and how holders are reviewed).

Additional RBAC-specific questions:

- What are the real job functions that map to roles?
- Does access to a contract include its chat history from other users? Proposed: no.

Confirmed in P-04 (F-08): `contract:read_all` widens `SELECT` policies only; new contracts are
created in the uploader's department; `contract:change_department` is a permission code (holders
**[OPEN-15]**); moves only via `authz.move_contract`.

Answered by ADR-0002: the uploader's department owns an uploaded contract; no time-limited grants
are needed.
