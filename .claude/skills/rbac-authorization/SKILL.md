---
name: rbac-authorization
description: Permission-based RBAC and city-based contract access rules for Lease-RAG. Read before adding or changing endpoints, permission checks, role or permission management, city grants, contract city assignment or moves, or renewal links.
---

# RBAC and city-based authorization

Full design: `docs/security/rbac-authorization.md`. Access model: `docs/adr/0008-city-based-access.md`
(it supersedes the department scope of ADR-0002).
Roles and permission codes are proposals.

## Model

- **RBAC** answers *what* a user may do: `users → user_roles → roles → role_permissions → permissions`.
- **City grants** answer *which contracts*: the contract's `city_id` is one of the active user's
  cities (`user_cities`), or the user holds `contract:read_all` (read only, never writes).
- A contract has at most one city (the property city); a user may hold many. No city → no
  contracts (unless `contract:read_all`). Inactive → nothing.
- A new contract is **unassigned**: it references the reserved `UNASSIGNED` system city (`city_id`
  is never `NULL`), visible only to `contract:read_all`, to admins with `contract:assign_city`
  (read only), and to the service principal while an open ingestion job exists for it.
- Both must pass. Absence means deny. There are no deny rules.
- No per-contract or temporary grants in v1 (`contract_access` superseded by ADR-0002).

## Writing an endpoint

Declare the required permission on the route, for example `require_permission("contract:read")`.
A route with no declaration must fail CI. Per request, in this order (`rbac-authorization.md` §7):

1. Authenticate server-side; `user_id` comes from the server-side session only.
2. Open one transaction and set the user context (see the `database-security` skill).
3. Load the user's active status and permissions inside that transaction (RLS: own rows only).
4. Check the declared permission. Inactive → deny. This happens before any resource query.
5. Load the resource through the scoped repository. RLS filters it.
6. No row → `404`, identical for missing and forbidden.
7. Audit denials and sensitive operations with IDs only.

Login: map the identity-provider subject with `authz.resolve_login(external_subject)` only. It
returns a user ID for an active user, else `NULL` (unknown and inactive look the same).

## Rules

- Check **permissions**, never role names. No `if user.role == "admin"`.
- Keep permission checks in one module (dependency or decorator).
- Permission codes are defined in code and seeded. Do not create permissions at runtime.
- Ignore any role, permission, user ID, city ID, or scope sent by the client.
- Request schemas list allowed fields explicitly. `role`, `is_admin`, `user_id`, `city_id`,
  `granted_by` are never accepted from input.
- Hiding a button in the frontend is not authorization.

## Managing roles, permissions, cities, and renewals

- New users have no roles and no cities.
- Only actors with the matching management permission may change roles, permissions, a user's
  cities, a contract's city, or a renewal link.
- A user cannot assign a role, a city, or `contract:read_all` to themselves.
- An actor cannot grant more than they hold.
- The last administrator cannot be removed.
- Changes go through the permission-checked `authz` database functions (or admin service), not
  direct DML from the runtime role.
- City grants: **only** `authz.grant_city` / `authz.revoke_city` (for example `user:manage_cities`).
  A system city (`UNASSIGNED`) can never be granted.
- A contract's first city: **only** `authz.assign_contract_city` (`contract:assign_city`), by which
  an admin confirms or corrects the stored suggestion. A suggestion is never applied by itself.
  Automatic assignment is disabled by configuration; if ever enabled it may only move
  `UNASSIGNED` → city, never city → city.
- Moving a contract between cities: **only** `authz.move_contract(contract_id, target_city_id)`.
  It checks `contract:change_city` for the actor, rejects inactive actors and unknown cities, and
  audits in the same transaction. `lease_app` has no `UPDATE` on `contracts.city_id`.
- Contract terms (start date, end date, annual rent, Hijri dates; P-21, F-139): **only**
  `authz.confirm_contract_terms` and `authz.confirm_contract_with_terms`
  (`contract:confirm_terms`, administrators). `lease_app` and the loader have no `UPDATE` on
  those columns. An extracted value is never written to them by itself; once the terms are
  confirmed, reads use the row only.
- Showroom name (P-22, 0034): the file name only **suggests** it
  (`contract_documents.showroom_suggested`, written only by `ingest.enqueue_document` /
  `ingest.enqueue_version`); `contracts.showroom_name` is written only by the two terms
  functions above. The file name is never a path or an item ID, and is never logged.
- Renewal links: **only** `authz.link_renewal` (`contract:assign_city`, F-120), after a user confirms a
  suggestion; the actor must be able to access both contracts (ADR-0006).
- Re-processing: **only** `authz.request_reprocess` (`contract:reprocess`), audited; it opens an
  ingestion job. No per-user upload in v1.
- `contract:read_all` is high-risk: every assignment and removal is audited; holder count reportable.
  Only the administrator holds it, granted only by the bootstrap tool (`authz.bootstrap_grant_read_all`);
  `authz.grant_role` refuses it (`rejected:reserved_role`). A read allowed only by `read_all` must
  write an audit row (user, contract ID, operation, no content) — add it to any new read path.
- Archived contracts: hidden from city users and the assignment queue; never assigned, moved, or
  re-processed; no DELETE path exists for contract data.
- Every change writes an audit row: actor, target, action, time.
- Invalidate cached permissions on every change. Moves take effect on the next request.

## Tests required with any authorization change

- Endpoint × role matrix.
- Cross-city access by ID and by contract number returns `404`; so does an unassigned contract.
- No city → nothing; several cities → exactly their union; inactive → nothing;
  `contract:read_all` → read all, write none outside own cities.
- A suggestion never changes a contract's city; automatic assignment is off by default.
- A renewal chain shows only the contracts the user may see.
- Self-assignment, over-granting, and mass-assignment attempts are rejected.
- Granting or revoking a city, or moving a contract, takes effect on the next request;
  `authz.move_contract` rejects actors without `contract:change_city`, inactive actors, and
  unknown cities.
- `authz.resolve_login` returns `NULL` for unknown and inactive subjects alike.
- Forged identity fields (including `city_id`) in body, query, and headers are ignored.

## Undecided — do not decide in code

The labelled set for automatic city assignment (OPEN-21).

Decided, do not reopen in code: only the administrator holds `contract:read_all` (OPEN-16); authentication is OIDC behind the `Authenticator` interface, users
are provisioned beforehand and never created at first login (OPEN-14, ADR-0012); the rent
department manager is the administrator, no second approver, guards stay (OPEN-15); the
administrator maintains the city list through `authz.add_city` / `authz.add_city_variant`
(OPEN-20); contracts are not deleted, erroneous documents are archived (OPEN-5).
See `docs/security/database-security.md` §16.
