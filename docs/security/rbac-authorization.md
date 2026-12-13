# Lease-RAG — RBAC and Contract-Level Authorization

| | |
|---|---|
| Status | **Proposed** — design only. No tables, migrations, or authorization code exist. |
| Companion | [database-security.md](database-security.md) — roles, RLS mechanics, vector security, indexing |

Role names, permission codes, and table shapes below are proposals. They are not final.
**[OPEN-n]** references point to [database-security.md §16](database-security.md#16-open-business-decisions).

---

## 1. Two separate questions

| Question | Answered by | Example |
|---|---|---|
| **What** may this user do? | RBAC: user → roles → permissions | "May upload contracts", "may manage users" |
| **Which contracts** may they do it to? | Contract-level access: `contract_access` | "Contracts 12, 40, and 77" |

Both must pass. A permission without a contract grant gives access to nothing. A contract grant
without the permission does not allow the operation.

Five concerns are kept in separate modules, so that none of them can quietly do another's job:

| Concern | Responsibility |
|---|---|
| Authentication | Proves who the user is. Produces an internal `user_id`. Method undecided **[OPEN-14]** |
| Authorization | Decides allow/deny for an operation on a resource |
| Role management | Assigning roles to users |
| Permission management | Defining permissions and attaching them to roles |
| Contract-level access | Granting and revoking access to specific contracts |

## 2. Proposed entities

Illustrative. Column lists show the security-relevant fields only.

| Table | Key columns | Constraints | Indexes |
|---|---|---|---|
| `users` | `id uuid PK`, `external_subject`, `email`, `is_active`, `created_at` | `UNIQUE (external_subject)`, `UNIQUE (lower(email))` | PK, unique indexes |
| `roles` | `id uuid PK`, `name`, `description`, `is_system` | `UNIQUE (name)` | PK, unique |
| `permissions` | `id uuid PK`, `code`, `description` | `UNIQUE (code)`, `CHECK` on code format (`resource:action`) | PK, unique |
| `user_roles` | `user_id FK`, `role_id FK`, `granted_by FK users`, `granted_at` | `PK (user_id, role_id)`, FKs `ON DELETE CASCADE` from user and role | PK, `(role_id)` |
| `role_permissions` | `role_id FK`, `permission_id FK` | `PK (role_id, permission_id)` | PK, `(permission_id)` |
| `contracts` | `id uuid PK`, `contract_number`, `status`, `created_by FK users`, `created_at`, `deleted_at?` | `UNIQUE (contract_number)` (scope per **[OPEN-1]**) | PK, unique, partial on live rows |
| `contract_access` | `id uuid PK`, `contract_id FK`, `user_id FK`, `access_level`, `granted_by FK users`, `granted_at`, `expires_at?` | `UNIQUE (user_id, contract_id)`, `CHECK (access_level IN (…))`, `CHECK (expires_at > granted_at)` | unique `(user_id, contract_id)`, `(contract_id)` |

Notes:

- Primary keys are UUIDs. This avoids enumeration but is **not** an access control.
- `contract_number` is a business identifier. It is never used as proof of access.
- `access_level` (for example `read`, `manage`) is proposed so that contract grants can differ in
  strength. Whether more than one level is needed is open **[OPEN-2]**.
- If department or portfolio access is confirmed, a group-grant table is added instead of
  generating per-user rows. Not designed yet.
- No `organization_id` column is proposed, because no tenant model is confirmed **[OPEN-1]**.

### Example permission codes (not final)

`contract:read`, `contract:upload`, `contract:delete`, `contract:grant_access`, `chat:query`,
`user:manage`, `role:manage`, `audit:read`.

Possible starting roles — to be confirmed with the business: administrator, contract manager,
reader, auditor. The code must work unchanged if these are renamed or split.

## 3. How users receive roles

1. A user record is created on first successful authentication or by an administrator **[OPEN-14]**.
   A new user has **no roles and no contract access**.
2. An actor holding `user:manage` assigns a role through the role-management API.
3. The service verifies the actor's permission, writes `user_roles` with `granted_by`, and records
   an audit event.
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

## 5. How contract-level access is granted

1. An actor needs **both** `contract:grant_access` and their own `manage`-level grant on that
   contract (unless a global administration rule is approved, **[OPEN-3]**).
2. The service writes a `contract_access` row with `granted_by`, optional `expires_at`, and an audit event.
3. Revocation deletes the row. The next query by that user no longer sees the contract or anything
   derived from it, including in vector search.
4. Whether the uploader gets access automatically is a business decision; proposed default is yes,
   written in the same transaction as the contract row.
5. Users cannot grant access to themselves.

## 6. Who can change authorization data

The runtime database role (`lease_app`) has **no** `INSERT`, `UPDATE`, or `DELETE` privilege on
`roles`, `permissions`, `role_permissions`, `user_roles`, or `contract_access`.

Proposed mechanism: a small set of `SECURITY DEFINER` functions (for example `authz.grant_role`,
`authz.grant_contract_access`), owned by a `NOLOGIN` role, with pinned `search_path` and `EXECUTE`
granted only to `lease_app_rw`. Each function:

- reads the actor from the transaction context,
- re-checks the actor's permission inside the database,
- applies the guards in sections 3 and 5,
- writes the change and the audit row together.

Result: even a bug or injection in the API layer cannot insert an arbitrary grant with plain SQL.
The alternative (a separate admin service with its own database role) is equally acceptable and
will be chosen at implementation.

## 7. API authorization flow

For every protected request, in this order:

1. **Authenticate.** Verify the session or token server-side. Derive `user_id`. Reject if inactive.
2. **Load permissions** for that `user_id` from the database (short-lived cache allowed; must be
   invalidated on role or permission change).
3. **Check the operation permission** declared on the endpoint, for example
   `require_permission("contract:read")`. Endpoints without a declared permission fail a CI check.
4. **Open a transaction and set context** with `set_config('app.user_id', <user_id>, true)`.
5. **Fetch the resource through the scoped data layer.** RLS filters the rows.
6. **No row → 404.** The response is identical for "does not exist" and "not yours".
7. **Record** denials and sensitive operations in the audit log, with IDs only.

Rules:

- Authorization is expressed as permission checks, never as `if user.role == "admin"`. Role names
  appear only in seed data and admin screens.
- The frontend may hide buttons, but that is presentation. Every decision is re-made on the server.
- Roles, permissions, user IDs, and scope sent by the client are ignored. Only the contract ID is
  taken from the request, and only as a lookup key that must pass steps 3–6.
- Permission checks live in one module (dependency / decorator), not scattered through handlers.

## 8. PostgreSQL RLS enforcement

Mechanics are specified in [database-security.md §5](database-security.md#5-row-level-security). In short:

- RLS is enabled and forced on contracts and every derived table.
- Policies allow a row only when a current `contract_access` grant exists for
  `current_setting('app.user_id', true)`.
- The runtime role has no `BYPASSRLS` and owns no tables.
- Context is transaction-local, so pooled connections do not carry it between requests.
- No context means no rows.
- The database resolves roles and permissions from its own tables. The application does not tell
  the database what the user is allowed to do; it only says who the user is.

`contract_access`, `user_roles`, and `chat_sessions` are themselves RLS-protected: a user sees
their own rows; administrative listing goes through permission-checked functions. The runtime
(and, if adopted, ingestion) group role reads `contract_access` only through column-level `SELECT`
on `(user_id, contract_id, access_level, expires_at)`, limited to the current user's rows
([database-security.md §5.4](database-security.md#54-policy-shape)).

## 9. Vector retrieval

- Chunks and embeddings carry `contract_id` and use the same policy as contracts, so similarity
  search runs only over rows the user may see.
- The retrieval service runs inside the user's transaction context. It has no privileged path.
- The retrieval service re-verifies returned chunk → contract → access before building the prompt.
- The LLM receives only authorized chunks. It cannot request chunks by ID outside the scoped tools.
- Citations returned to the user are re-checked when chat history is read later.

Details: [database-security.md §9](database-security.md#9-vector-retrieval-security-pgvector).

## 10. Preventing IDOR / BOLA

| Rule | Detail |
|---|---|
| Every object lookup is scoped | No `get_by_id(id)` in the data layer without user context. Repositories require it by signature |
| Same response for missing and forbidden | `404` in both cases, same body, comparable timing. No "exists but forbidden" signal |
| Child objects are checked through their parent | Chunk, page, field, document file, chat message: access derives from the contract or owning user, not from knowing the child ID |
| Identifiers are not credentials | UUIDs, contract numbers, file names, and chunk IDs grant nothing |
| Lists and search are filtered | Including counts, facets, autocomplete, and "similar contracts" |
| Bulk operations check every item | One unauthorized ID fails or is silently excluded, consistently |
| File downloads use the same check | No direct or guessable storage URLs. Signed URLs, if used, are short-lived and issued after the check |
| Write paths check the target too | Moving or linking a record to another contract requires access to both |
| Exports and background jobs carry the requesting user | A job never runs with broader access than the user who started it |

## 11. Preventing privilege escalation

- New users start with nothing.
- Self-assignment of roles and self-granting of contract access are rejected in the service and in
  the database functions.
- An actor cannot grant permissions or access levels they do not hold.
- Mass assignment is blocked: request schemas list allowed fields explicitly, so fields like
  `role`, `is_admin`, `user_id`, `granted_by` cannot be set from input.
- Permission caches are invalidated on change; deactivating a user takes effect on the next request.
- The runtime database role cannot write authorization tables directly (section 6).
- All changes to roles, permissions, and grants are audited with actor and target.

## 12. Authorization events logged

Logged: role assigned/removed, permission attached/detached, contract access granted/revoked/expired,
denied requests (user, permission, resource ID, reason code), administrator actions, authentication
failures.

Not logged: contract text, chunk text, extracted fields, question text, tokens, passwords.

## 13. How authorization is tested

| Area | Tests |
|---|---|
| Permission matrix | Each endpoint × each role: allowed or denied as specified. Generated from the endpoint declarations so new endpoints are covered automatically |
| Undeclared endpoints | CI fails if a route has no permission declaration and is not on the public allow-list |
| IDOR / BOLA | User A requests every object type belonging to user B by ID and by contract number: `404`, identical to a non-existent ID |
| Child objects | Chunk, page, field, file, chat message fetched directly by ID across users |
| RLS at SQL level | As `lease_app` with user A's context: zero rows from B's contracts in every protected table; zero rows with no context |
| Vector retrieval | A query that semantically matches B's contract returns nothing from it for user A, at SQL level and through the retrieval service |
| Revocation | Access removed → next request denied, including retrieval and cached permissions |
| Escalation | Self-role-assignment, self-grant, granting a higher role than held, mass-assignment payloads, removing the last administrator |
| Client-supplied identity | Forged `user_id`, role, or permission in body, query, and headers is ignored |
| Pool isolation | Alternating users on a single pooled connection never see each other's rows |
| Audit | Each denial and each authorization change produces exactly one audit row with no contract content |

Tests run against a real PostgreSQL instance with the real roles, not against a superuser
connection and not against mocks, because superusers bypass RLS and would make every test pass.

## 14. Unresolved authorization decisions

See [database-security.md §16](database-security.md#16-open-business-decisions). The ones that block
this design directly: OPEN-1 (organizations), OPEN-2 (grant granularity), OPEN-3 (read-all role),
OPEN-14 (authentication method), OPEN-15 (administrators and approval).

Additional RBAC-specific questions:

- What are the real job functions that map to roles?
- Does the uploader automatically get access to the contract they upload?
- Are time-limited grants needed (external auditors, temporary staff)?
- Does access to a contract include its chat history from other users? Proposed: no.
