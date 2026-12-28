# Lease-RAG — RBAC and City-Based Authorization

| | |
|---|---|
| Status | **Partly implemented (Phase 3a, P-12; Phase 3b, P-13)**, local development with synthetic data: the tables, RLS, the `authz` functions for roles, city grants, a contract's city and the city list, sessions, and the permission dependency of the API — see [the Phase 3a plan](../design/phase3a-plan.md); archiving, re-processing requests, the job-scoped loader, the first-administrator bootstrap, and the `read_all` read audit — see [the Phase 3b plan](../design/phase3b-plan.md). Not built: renewal links, per-field permissions, the management screens. Access model decided in [ADR-0008](../adr/0008-city-based-access.md) (city scope; it supersedes the department scope of [ADR-0002](../adr/0002-department-based-access.md), whose other decisions stand) |
| Companion | [database-security.md](database-security.md) — roles, RLS mechanics, vector security, indexing |

Role names, permission codes, and table shapes below are proposals. They are not final.
**[OPEN-n]** references point to [database-security.md §16](database-security.md#16-open-business-decisions).

---

## 1. Two separate questions

| Question | Answered by | Example |
|---|---|---|
| **What** may this user do? | RBAC: user → roles → permissions | "May confirm a contract's city", "may manage users" |
| **Which contracts** may they do it to? | City grants: the contract's city is one of the user's cities, or the user holds `contract:read_all` (read only) | "All contracts of the cities granted to this user" |

Both must pass. A permission without a city grant (or `contract:read_all`) gives access
to nothing. A city grant without the permission does not allow the operation. A contract that has
no confirmed city yet sits in the reserved `UNASSIGNED` city, which no user can be granted.

Five concerns are kept in separate modules, so that none of them can quietly do another's job:

| Concern | Responsibility |
|---|---|
| Authentication | Proves who the user is. Produces an internal `user_id`. OIDC behind the `Authenticator` interface ([ADR-0012](../adr/0012-authentication.md)); Phase 3a has the development login only |
| Authorization | Decides allow/deny for an operation on a resource |
| Role management | Assigning roles to users |
| Permission management | Defining permissions and attaching them to roles |
| City management | Granting and revoking cities for users; confirming a contract's city; moving a contract between cities; maintaining the city list (`authz.add_city`, `authz.add_city_variant`, permission `city:manage`; OPEN-20 decided) |

## 2. Proposed entities

Illustrative. Column lists show the security-relevant fields only.

| Table | Key columns | Constraints | Indexes |
|---|---|---|---|
| `cities` | `id uuid PK`, `code`, `name`, normalized Arabic spelling variants, `is_system` (true only for the reserved `UNASSIGNED` row) | `UNIQUE (code)`, `UNIQUE (name)`, exactly one system row | PK, unique |
| `users` | `id uuid PK`, `external_subject`, `email`, `is_active`, `created_at` (the service principal of [ADR-0007](../adr/0007-folder-sync-microsoft-graph.md) is a non-person row here) | `UNIQUE (external_subject)`, `UNIQUE (lower(email))` | PK, unique indexes |
| `user_cities` | `user_id FK`, `city_id FK`, `granted_by FK users`, `granted_at` | `PK (user_id, city_id)`, FKs `ON DELETE CASCADE` from user | PK, `(city_id)` |
| `roles` | `id uuid PK`, `name`, `description`, `is_system` | `UNIQUE (name)` | PK, unique |
| `permissions` | `id uuid PK`, `code`, `description` | `UNIQUE (code)`, `CHECK` on code format (`resource:action`) | PK, unique |
| `user_roles` | `user_id FK`, `role_id FK`, `granted_by FK users`, `granted_at` | `PK (user_id, role_id)`, FKs `ON DELETE CASCADE` from user and role | PK, `(role_id)` |
| `role_permissions` | `role_id FK`, `permission_id FK` | `PK (role_id, permission_id)` | PK, `(permission_id)` |
| `contracts` | `id uuid PK`, `contract_number`, `city_id FK cities NOT NULL` (the reserved `UNASSIGNED` city until an admin confirms the property city), `status` (`active`, `expired`, `renewed`, `archived`), `renews_contract_id FK contracts NULL`, `created_by FK users`, `created_at`, `deleted_at?` | `UNIQUE (contract_number)` (whole database, [ADR-0001](../adr/0001-single-organization.md)), `UNIQUE (id, city_id)`, `CHECK` on status | PK, unique, `(city_id)`, `(renews_contract_id)`, partial on live rows and on unassigned rows |

Every contract-derived child table (documents, pages, fields, chunks, embeddings, extraction runs)
carries `contract_id` **and** `city_id` with a composite foreign key
`(contract_id, city_id)` → `contracts (id, city_id)` `ON UPDATE CASCADE`. A city suggestion
(method, text-layer or OCR source, confidence) is stored per contract in its own protected table;
it is data for the admin queue, never an access decision. See
[database-security.md §3](database-security.md#3-authorization-and-isolation-model).

Notes:

- Primary keys are UUIDs. This avoids enumeration but is **not** an access control.
- `contract_number` and `city_id` are identifiers. Neither is ever used as proof of access.
- No `organization_id` column: single organization ([ADR-0001](../adr/0001-single-organization.md)).
- Superseded by ADR-0002: the per-contract grant table `contract_access` (with `access_level` and
  `expires_at`) is removed from the v1 design.
- Superseded by ADR-0008: `departments`, `users.department_id`, `contracts.department_id`.

### Example permission codes (not final)

`contract:read`, `contract:delete`, `contract:read_all`, `contract:assign_city`,
`contract:confirm_terms` (administrators only, P-21),
`contract:read_details` (the admin contracts table, P-23: it opens the table, never a row),
`contract:upload` (P-23, OPEN-31; role `contract_uploader`, and the `administrator` role),
`contract:change_city`, `contract:reprocess`, `contract:ingest`
(service principal only),
`chat:query`, `user:manage`, `user:manage_cities`, `role:manage`, `audit:read`.

(`contract:grant_access` was removed with per-contract grants — superseded by ADR-0002.
`contract:change_department` became `contract:change_city` — ADR-0008. `contract:upload` is not
part of v1: contracts arrive through the folder sync — ADR-0007.)

Uploads as built (P-23): `POST /api/uploads` and the reads of one's own uploads need
`contract:upload`; a user sees only their own uploads, whatever else they may read. The
administrator's list, detail, page image, accept and reject under `/api/admin/uploads` need
`contract:assign_city`; an unknown upload and one the caller may not decide both answer `404`.

Possible starting roles — to be confirmed with the business: administrator, contract manager,
reader, auditor. The code must work unchanged if these are renamed or split.

## 3. How users receive roles

1. A user record is created by the administrator **before** the user's first login
   ([ADR-0012](../adr/0012-authentication.md)); a successful authentication never creates one.
   A new user has **no roles and no cities**, so they see nothing. (The function that creates a
   user is not built yet; the development users come from the seed.)
2. An actor holding `user:manage` assigns a role through the role-management API.
3. The service verifies the actor's permission, writes `user_roles` with `granted_by` through the
   `authz` functions, and records an audit event.
4. Guards:
   - A user cannot assign a role to themselves.
   - An actor cannot assign a role carrying permissions the actor does not hold.
   - The last holder of the administrator role cannot be removed.
   - No second approver is required (OPEN-15, decided): the rent department manager is the
     administrator. The guards above stay.
   - As built: "the last holder cannot be removed" is checked as "at least one active user must
     still hold `user:manage`".

## 4. How roles receive permissions

- The permission catalogue is defined in code and seeded by migration. Permissions are not created
  at runtime, so every permission code that exists is one the code actually checks.
- `role_permissions` rows are changed only by an actor holding `role:manage`, through the
  permission-management API, with an audit event.
- System roles (`is_system = true`) cannot be deleted or stripped of permissions through the API.
- A user's effective permissions are the union of the permissions of their roles. There are no
  deny rules; absence means deny.

## 5. How city access works

Decided in [ADR-0008](../adr/0008-city-based-access.md).

1. **Users.** An actor holding `user:manage_cities` grants or revokes a city for a user through
   `authz.grant_city` / `authz.revoke_city`, with an audit event. A user may hold many cities. A
   user cannot grant a city to themselves. Without a city, a user sees no contracts unless they
   hold `contract:read_all`.
2. **Contracts.** A contract has at most one city: the **property** city. A new contract arrives
   through the folder sync ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)) with no city
   (**unassigned**: it references the reserved `UNASSIGNED` system city; `city_id` is never
   `NULL`). It is visible only to holders of `contract:read_all`, to admins holding
   `contract:assign_city` (read only), and to the service principal while an open ingestion job
   exists for it.
3. **Assigning the city.** The system stores a suggestion (method, text-layer or OCR source,
   confidence). An admin holding `contract:assign_city` confirms or corrects it through
   `authz.confirm_contract` (city and number together, for a contract in the confirmation queue)
   or `authz.assign_contract_city` (city alone, only once the number is confirmed), with an audit
   row; a bulk-confirmation screen calls the same functions per contract. A suggestion is never applied by itself. The contract becomes visible to
   a city's users only after this step.
4. **Automatic assignment** exists as a capability and is disabled by configuration. Enabling it
   needs measured precision of at least 99 % on at least 100 contracts with a known property city
   (**[OPEN-21]**) and the three-signal rule of ADR-0008. It may only move `UNASSIGNED` → city,
   never city → city.
5. **Moving a contract.** Only through `authz.move_contract(contract_id, target_city_id)`
   (section 6), which checks `contract:change_city` for the actor and writes the audit row.
   `ON UPDATE CASCADE` moves all derived rows in the same transaction. The move takes effect on the
   next query, including vector search. A re-extraction that finds a different city only flags the
   contract.
6. **Renewals** ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)). A renewal is a new
   contract with its own city assignment. The link to its predecessor is suggested by the system
   and written only through `authz.link_renewal` by an actor holding `contract:assign_city` (F-120) who
   may access both contracts. Access is per contract: a user may see only part of a chain.
7. **Deactivation.** An inactive user sees nothing, whatever their cities or permissions.
8. **`contract:read_all`** lets an active user read every contract and its derived data, including
   unassigned contracts. It never allows writes. It is high-risk: assigned only through the
   `authz` functions, every assignment and removal audited, holder count reportable. Second
   approver: none (OPEN-15, decided). **Holder (OPEN-16, decided 2026-12-14):** only the rent
   department manager (the administrator), granted **only through the bootstrap path**
   (`authz.bootstrap_grant_read_all`); `authz.grant_role` / `revoke_role` refuse a role carrying
   `contract:read_all` or `contract:ingest` (`rejected:reserved_role`), even for an administrator
   who holds it. Every read allowed **only** by this permission (not by the reader's own cities)
   writes one audit row: user, contract ID, operation, no content. For keyword search
   (operation `search`) this means every contract of which a passage is **returned**, written
   in the transaction of the read: if the row cannot be written, no result is returned. A
   chunk that is visible only through this permission and is not returned can still take part
   in the ranking (the term weights are counted over all rows the caller may read); that
   influence alone writes no audit row — accepted, informational (Architect, 2026-12-15, F-98).
10. **Archived contracts** (P-13). Archiving (`authz.archive_contract`, permission
   `contract:archive`, reason code) hides a contract and all its derived rows from city users and
   the assignment queue; holders of `contract:read_all` or `contract:archive` still read them, read
   only. An archived contract cannot be assigned, moved, or re-processed until unarchived. No
   contract is deleted.
9. **Per-contract and temporary grants** are not part of v1 (superseded by ADR-0002). The earlier
   grant procedure (grant row, `manage` level, expiry) was removed. Adding them needs a new ADR.

## 6. Who can change authorization data

The runtime database role (`lease_app`) has **no** `INSERT`, `UPDATE`, or `DELETE` privilege on
`roles`, `permissions`, `role_permissions`, `user_roles`, `cities`, `user_cities`,
`users.is_active`, `contracts.city_id`, or `contracts.renews_contract_id`.

Proposed mechanism: a small set of `SECURITY DEFINER` functions, owned by a `NOLOGIN` role, with
pinned `search_path` and `EXECUTE` granted only to `lease_app_rw`. Each function:

- reads the actor from the transaction context,
- re-checks the actor's permission inside the database,
- applies the guards in sections 3 and 5,
- writes the change and the audit row together.

| Function | Only way to… | Permission (example) | Rejects |
|---|---|---|---|
| `authz.grant_role` and related | change roles and permissions | `user:manage`, `role:manage` | section 3 guards |
| `authz.grant_city` / `authz.revoke_city` | write `user_cities` | `user:manage_cities` | self-grant, inactive actor, unknown city, a new grant of an inactive city (F-104), **system city** (the reserved `UNASSIGNED` city can never be granted) |
| `authz.assign_contract_city(contract_id, city_id)` | give an unassigned contract its city (`UNASSIGNED` → city) | `contract:assign_city` | inactive actor, unknown city, inactive city (F-104), system city as target, a contract that is not in the reserved city, a contract whose number is not confirmed |
| `authz.confirm_contract(contract_id, city_id, contract_number)` | confirm the city and number of a contract in the confirmation queue (`UNASSIGNED` → city) | `contract:assign_city` AND `contract:confirm_terms` (0033, OPEN-26 decision 6: the first confirmation is for administrators) | inactive actor, invalid or provisional number, a number used by another contract, unknown, inactive or system city, a contract that is not in the reserved city, an archived contract |
| `authz.move_contract(contract_id, target_city_id)` (decided P-04, F-08; city scope per ADR-0008) | move a contract between cities | `contract:change_city` | inactive actor, unknown target city, inactive target city (F-104; moving out of one is allowed), system city as source or target |
| `authz.confirm_contract_with_terms(contract_id, city_id, contract_number, renews_contract_id, terms, version)` (P-21, 0033) | the confirmation above, the optional renewal link and the terms (start date, end date, annual rent, Hijri dates, the two "not stated" marks), all or nothing | `contract:confirm_terms` (and what `authz.confirm_contract` / `authz.confirm_renewal` check) | everything those refuse; terms that are malformed, out of range, or silently empty (no end date or rent without its mark); a stale version token (`authz.terms_version`) |
| `authz.confirm_contract_terms(contract_id, terms, reason, version)` (P-21, 0033) | confirm or correct the terms of a contract whose number is confirmed; one contract per call; old and new values in the audit row | `contract:confirm_terms` | inactive actor, a contract the actor cannot read (same answer as a missing one), a waiting or archived contract, unacceptable terms, a stale version token (the terms were confirmed, or the document was read again, since the caller loaded them), a change of a confirmed value without a reason |
| the showroom name (P-22, 0034) | written only by the two terms functions above, when the terms name it (`showroom_name`: text, or null to clear); the suggestion from the file name is written only by `ingest.enqueue_document` / `ingest.enqueue_version`; every confirmation also records the suggestion it was made beside (`showroom_seen`), which the review state compares with a later version | `contract:confirm_terms` for the name; the fetcher login for the suggestion | a name with a control, format or private-use character, a path separator, tatweel or a space other than U+0020, not NFC, longer than 120 characters, or not trimmed (`invalid_showroom`); at registration such a name is not stored and the registration goes on |
| `authz.link_renewal(contract_id, predecessor_contract_id)` | write `contracts.renews_contract_id` | `contract:assign_city` (F-120) | inactive actor, an actor without access to both contracts |
| `authz.update_user(user_id, is_active, city_ids, can_upload)` (P-23, 0036) | `authz.update_user` of 0024 with the right to upload: gives or takes the `contract_uploader` role through `authz.grant_role` / `authz.revoke_role` (their audit rows), after every check of every given value; nothing changes when one part is refused | `user:manage` for `can_upload` and the active flag, `user:manage_cities` for the cities | inactive actor, the own account, an unknown user or service principal, an actor who does not hold every permission of the role (`exceeds_actor`) |
| `authz.contract_confirmers(contract_ids)` (P-23, 0036) | reads who confirmed the number and the terms of up to 100 contracts: user ID and display name only | `contract:read_details` AND the contract is readable by the actor | no row for a contract out of scope or unknown, for an actor without the permission, or for a longer list |
| `authz.list_uploaders()` (P-23, 0036) | the people who hold the `contract_uploader` role (`can_upload` of the user list) | `user:manage` or `user:manage_cities` | no row otherwise |
| `authz.fold_search(text)` (P-23, 0036) | the folded form in which the `q` of a contract list is compared on both sides; reads no table | none (pure) | |
| `authz.request_page_image_backfill(limit)` (0035, F-141) | one `reprocess` job (reason `page_images`) for each current document, of a contract the actor can read, that lacks page images and has no open job; oldest first, at most `limit` (1 to 500) | `contract:reprocess` | inactive actor, an actor without the permission (returns NULL; audited) |
| page images (0035, F-141) | `app.page_images` is written only by the loader inside its running job; read by `lease_app` under the policy of `app.contract_pages`. `authz.confirm_contract` and `authz.confirm_contract_terms` refuse (`no_page_images`) while the contract's current document has no image for every page | `contract:read` for `GET /contracts/{id}/pages/{n}/image` | the same `404` for every reason; each served image is audited as `contract.read` with the page |
| `authz.request_reprocess(contract_id, reason)` (decided P-09) | open an ingestion job by a person; a bulk re-run is a batch of these | `contract:reprocess` | inactive actor, an actor without access to the contract |

For moves and assignments, derived rows change in the same transaction through the composite
foreign key `ON UPDATE CASCADE`; the first assignment is an ordinary move from the reserved city
(architecture ARCH-11, decided). No function returns a contract to the reserved city: a wrong
assignment is corrected with `authz.move_contract` to the right city (confirmed P-10).

The folder-sync fetcher has its own entry point outside this set: `ingest.enqueue_document(...)`,
the only thing its database role may execute
([database-security.md §4](database-security.md#4-database-roles-and-privileges)).
`lease_app` has no `UPDATE` privilege on `contracts.city_id`, and the `UPDATE` policy's
`WITH CHECK` blocks writing a row into another city as well. These permissions are held by the
administrator, the rent department manager (OPEN-15, decided).

`authz.resolve_login` (section 7) belongs to the same set.

Result: even a bug or injection in the API layer cannot change a role, a city grant, a
contract's city, or a renewal link with plain SQL. The alternative (a separate admin service with its own
database role) is equally acceptable and will be chosen at implementation.

## 7. API authorization flow

For every protected request, in this order (decided P-04, finding F-06):

1. **Authenticate.** Verify the session or token server-side. `user_id` comes from the server-side
   session only.
2. **Open one transaction and set context** with `set_config('app.user_id', <user_id>, true)`.
3. **Load the user's active status and permissions** inside that transaction. RLS limits `users`
   and `user_roles` to the user's own rows, which is why the context comes first. A short-lived
   cache is allowed; it must be invalidated on any role, permission, or city-grant change.
4. **Check the operation permission** declared on the endpoint, for example
   `require_permission("contract:read")`. An inactive user is denied. Endpoints without a declared
   permission fail a CI check.
5. **Fetch the resource through the scoped data layer.** RLS filters the rows by the user's cities.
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

There is no first-login user creation: users are provisioned beforehand ([ADR-0012](../adr/0012-authentication.md)).

Rules:

- Authorization is expressed as permission checks, never as `if user.role == "admin"`. Role names
  appear only in seed data and admin screens.
- The frontend may hide buttons, but that is presentation. Every decision is re-made on the server.
- Roles, permissions, user IDs, city IDs, and scope sent by the client are ignored. Only the
  contract ID is taken from the request, and only as a lookup key that must pass steps 3–6.
- Permission checks live in one module (dependency / decorator), not scattered through handlers.

## 8. PostgreSQL RLS enforcement

Mechanics are specified in [database-security.md §5](database-security.md#5-row-level-security). In short:

- RLS is enabled and forced on contracts and every derived table.
- `SELECT` policies allow a row when the row's `city_id` is one of the current active user's
  cities, or the current active user holds `contract:read_all`; rows in the reserved `UNASSIGNED` city are
  also visible to an active holder of `contract:assign_city`. Write policies use the city branch only.
- The loader's policies use only the **job-scoped** branch: the actor holds `contract:ingest` and
  an open, claimed job exists for the contract (ADR-0007). No job, no access.
- The fetcher has no table privilege at all.
- The runtime role has no `BYPASSRLS` and owns no tables.
- Context is transaction-local, so pooled connections do not carry it between requests.
- No context means no rows.
- The database resolves cities and permissions from its own tables. The application does not
  tell the database what the user is allowed to do; it only says who the user is.

`users`, `user_cities`, `user_roles`, and `chat_sessions` are themselves RLS-protected: a user sees their own
rows; administrative listing goes through permission-checked functions. The runtime (and, if
adopted, ingestion) group role reads only the access-lookup columns — `users (id, is_active)`,
`user_cities (user_id, city_id)`, `user_roles (user_id, role_id)`, `role_permissions (role_id, permission_id)`,
`permissions (id, code)` — through column-level `SELECT`
([database-security.md §5.4](database-security.md#54-policy-shape)).

Superseded by ADR-0002: the column-level `SELECT` on `contract_access` and its own-rows policy (P-02 D-3).

## 9. Vector retrieval

- Chunks and embeddings carry `contract_id` and `city_id` and use the same policy as
  contracts, so similarity search runs only over rows the user may see.
- The retrieval service runs inside the user's transaction context. It has no privileged path.
- The retrieval service re-verifies returned chunk → contract → city access before building
  the prompt.
- The LLM receives only authorized chunks. It cannot request chunks by ID outside the scoped tools.
- Citations returned to the user are re-checked when chat history is read later (the contract may
  have moved to another city, or the user's grant may have been revoked, since).

Details: [database-security.md §9](database-security.md#9-vector-retrieval-security-pgvector).

## 10. Preventing IDOR / BOLA

| Rule | Detail |
|---|---|
| Every object lookup is scoped | No `get_by_id(id)` in the data layer without user context. Repositories require it by signature |
| Same response for missing and forbidden | `404` in both cases, same body, comparable timing. No "exists but forbidden" signal |
| Child objects are checked through their parent | Chunk, page, field, document file, chat message: access derives from the contract's city or the owning user, not from knowing the child ID |
| Identifiers are not credentials | UUIDs, contract numbers, city IDs, source item ids, source paths, file names, and chunk IDs grant nothing |
| Lists and search are filtered | Including counts, facets, autocomplete, and "similar contracts" |
| Bulk operations check every item | One unauthorized ID fails or is silently excluded, consistently |
| File downloads use the same check | No direct or guessable storage URLs. Signed URLs, if used, are short-lived and issued after the check |
| Write paths check the target too | Moving a contract to another city, or linking a renewal to its predecessor, requires the matching permission and access to both |
| Exports and background jobs carry the requesting user | A job never runs with broader access than the user who started it. Ingestion jobs run as the service principal, which reaches a contract only while an open job exists for it (ADR-0007) |
| Renewal chains are checked per contract | History mode returns only the contracts of a chain that the user may see, with no count or hint of the others (ADR-0006) |

## 11. Preventing privilege escalation

- New users start with nothing: no roles, no cities.
- Self-assignment of roles, of a city, and of `contract:read_all` is rejected in the service
  and in the database functions.
- An actor cannot grant permissions they do not hold.
- Mass assignment is blocked: request schemas list allowed fields explicitly, so fields like
  `role`, `is_admin`, `user_id`, `city_id`, `granted_by` cannot be set from input.
- Permission caches are invalidated on change; deactivating a user or changing their cities
  takes effect on the next request.
- The runtime database role cannot write authorization data directly (section 6).
- All changes to roles, permissions, city grants, contract cities, and renewal links are audited
  with actor and target.
- The service principal cannot log in interactively, holds no city and no `contract:read_all`, and
  cannot be granted them through the API.

## 12. Authorization events logged

Logged: role assigned/removed, permission attached/detached, city granted to or revoked from a
user, contract city assigned (suggestion confirmed or corrected; automatic if ever enabled),
contract moved between cities, renewal linked, `contract:read_all` assigned/removed (always), denied requests
(user, permission, resource ID, reason code), administrator actions, authentication failures.

Not logged: contract text, chunk text, extracted fields, question text, tokens, passwords.

Uploads (P-23): `upload.submit` (accepted and refused, with the reason code), `upload.scan`,
`upload.store`, `upload.accept`, `upload.reject`; a read of a waiting version's readings or
page image is `contract.read` with the upload ID. No file name and no text of the file.

## 13. How authorization is tested

| Area | Tests |
|---|---|
| Permission matrix | Each endpoint × each role: allowed or denied as specified. Generated from the endpoint declarations so new endpoints are covered automatically |
| Undeclared endpoints | CI fails if a route has no permission declaration and is not on the public allow-list |
| IDOR / BOLA | A user holding only city A requests every object type of city B, and of an unassigned contract, by ID and by contract number: `404`, identical to a non-existent ID |
| Child objects | Chunk, page, field, file, chat message fetched directly by ID across cities and users |
| RLS at SQL level | As `lease_app` with a city-A user's context: zero rows from city B and zero unassigned rows in every protected table; zero rows with no context, with no city, and for an inactive user; a user holding cities A and B sees exactly both |
| `contract:read_all` | Holder reads all cities and unassigned contracts; cannot write outside own cities; inactive holder sees nothing |
| Vector retrieval | A query that semantically matches a city-B or unassigned contract returns nothing from it for a city-A user, at SQL level and through the retrieval service |
| City assignment | A suggestion never changes a contract's city; only `authz.confirm_contract` and `authz.assign_contract_city` do; automatic assignment is disabled by default and, when enabled in a test, never overwrites an existing city |
| Moves and grants | Contract moved (only via `authz.move_contract`) or a user's city granted or revoked → the next request reflects it, including retrieval and cached permissions; a move without `contract:change_city`, by an inactive actor, or to an unknown city is rejected |
| Renewals | A chain shows only the contracts the user may see; a link is written only via `authz.link_renewal` |
| Service principal | No open job → no rows of that contract, whatever its city; a job survives assignment or a move; holds no `contract:read_all`; no chat tables |
| Reserved city | `UNASSIGNED` cannot be granted to any user or used as a move target |
| Fetcher | Can execute `ingest.enqueue_document` only; no direct table access |
| Login | `authz.resolve_login` returns `NULL` for unknown and inactive subjects and does not reveal which |
| Escalation | Self-role-assignment, self-granting a city, self-assigning `contract:read_all`, granting a higher role than held, mass-assignment payloads, removing the last administrator |
| Client-supplied identity | Forged `user_id`, role, permission, or `city_id` in body, query, and headers is ignored |
| Pool isolation | Alternating users on a single pooled connection never see each other's rows |
| Audit | Each denial and each authorization change produces exactly one audit row with no contract content |

SQL-level tests T1–T45 are listed in [database-security.md §15](database-security.md#15-security-testing).
Tests run against a real PostgreSQL instance with the real roles, not against a superuser
connection and not against mocks, because superusers bypass RLS and would make every test pass.

## 14. Authorization decisions

Decided 2026-12-13: OPEN-1 (single organization, [ADR-0001](../adr/0001-single-organization.md)),
OPEN-2 (per city, [ADR-0008](../adr/0008-city-based-access.md), superseding the department
scope of [ADR-0002](../adr/0002-department-based-access.md)) and OPEN-3 (`contract:read_all`
exists, ADR-0002).

Decided since (see [database-security.md §16](database-security.md#16-open-business-decisions)):
OPEN-14 (authentication, [ADR-0012](../adr/0012-authentication.md)), OPEN-15 (the rent department
manager is the administrator; no second approver), OPEN-20 (the administrator maintains the city
list).

Decided in P-13: OPEN-16 (only the administrator holds `contract:read_all`, through the bootstrap
path; reads allowed only by it are audited).

Still open: OPEN-21 (labelled set for automatic city assignment).

Additional RBAC-specific questions:

- What are the real job functions that map to roles?
- Does access to a contract include its chat history from other users? Proposed: no.

Confirmed in P-04 (F-08), city scope per ADR-0008: `contract:read_all` widens `SELECT` policies
only; `contract:change_city` is a permission code (holders **[OPEN-15]**); moves only via
`authz.move_contract`.

Superseded by ADR-0007 and ADR-0008: "new contracts are created in the uploader's department" and
"the uploader's department owns an uploaded contract" — contracts now arrive through the folder
sync, unassigned, and get their city by admin confirmation. No time-limited grants are needed
(ADR-0002, unchanged).
