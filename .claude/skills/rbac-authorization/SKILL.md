---
name: rbac-authorization
description: Permission-based RBAC and department-based contract access rules for Lease-RAG. Read before adding or changing endpoints, permission checks, role or permission management, department membership, or contract department moves.
---

# RBAC and department-based authorization

Full design: `docs/security/rbac-authorization.md`. Access model: `docs/adr/0002-department-based-access.md`.
Roles and permission codes are proposals.

## Model

- **RBAC** answers *what* a user may do: `users → user_roles → roles → role_permissions → permissions`.
- **Department membership** answers *which contracts*: the active user's `users.department_id`
  equals the contract's `department_id`, or the user holds `contract:read_all` (read only, never writes).
- A contract is in exactly one department; a user in at most one. No department → no contracts
  (unless `contract:read_all`). Inactive → nothing.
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
- Ignore any role, permission, user ID, department ID, or scope sent by the client.
- Request schemas list allowed fields explicitly. `role`, `is_admin`, `user_id`, `department_id`,
  `granted_by` are never accepted from input.
- Hiding a button in the frontend is not authorization.

## Managing roles, permissions, and departments

- New users have no roles and no department.
- Only actors with the matching management permission may change roles, permissions, a user's
  department, or a contract's department.
- A user cannot assign a role, a department, or `contract:read_all` to themselves.
- An actor cannot grant more than they hold.
- The last administrator cannot be removed.
- Changes go through the permission-checked `authz` database functions (or admin service), not
  direct DML from the runtime role.
- Moving a contract between departments: **only** `authz.move_contract(contract_id,
  target_department_id)`. It checks `contract:change_department` for the actor, rejects inactive
  actors and unknown departments, and audits in the same transaction. `lease_app` has no `UPDATE`
  on `contracts.department_id`.
- `contract:read_all` is high-risk: every assignment and removal is audited; holder count reportable.
- Every change writes an audit row: actor, target, action, time.
- Invalidate cached permissions on every change. Moves take effect on the next request.

## Tests required with any authorization change

- Endpoint × role matrix.
- Cross-department access by ID and by contract number returns `404`.
- No department → nothing; inactive → nothing; `contract:read_all` → read all, write none outside
  own department.
- Self-assignment, over-granting, and mass-assignment attempts are rejected.
- Moving a user or a contract takes effect on the next request; `authz.move_contract` rejects
  actors without `contract:change_department`, inactive actors, and unknown departments.
- `authz.resolve_login` returns `NULL` for unknown and inactive subjects alike.
- Forged identity fields (including `department_id`) in body, query, and headers are ignored.

## Undecided — do not decide in code

Authentication method and first-login user creation (OPEN-14), administrators, second approver,
and holders of `contract:change_department` (OPEN-15), who holds `contract:read_all` (OPEN-16).
See `docs/security/database-security.md` §16.
