---
name: rbac-authorization
description: Permission-based RBAC and contract-level access rules for Lease-RAG. Read before adding or changing endpoints, permission checks, role or permission management, or contract access grants.
---

# RBAC and contract-level authorization

Full design: `docs/security/rbac-authorization.md`. Roles and permission codes there are proposals.

## Model

- **RBAC** answers *what* a user may do: `users → user_roles → roles → role_permissions → permissions`.
- **Contract access** answers *which contracts*: `contract_access (user_id, contract_id)`.
- Both must pass. Absence means deny. There are no deny rules.

## Writing an endpoint

1. Authenticate server-side and derive `user_id`.
2. Declare the required permission on the route, for example `require_permission("contract:read")`.
   A route with no declaration must fail CI.
3. Open a transaction and set the user context (see the `database-security` skill).
4. Load the resource through the scoped repository. RLS filters it.
5. No row → `404`, identical for missing and forbidden.
6. Audit denials and sensitive operations with IDs only.

## Rules

- Check **permissions**, never role names. No `if user.role == "admin"`.
- Keep permission checks in one module (dependency or decorator).
- Permission codes are defined in code and seeded. Do not create permissions at runtime.
- Ignore any role, permission, user ID, or scope sent by the client.
- Request schemas list allowed fields explicitly. `role`, `is_admin`, `user_id`, `granted_by`
  are never accepted from input.
- Hiding a button in the frontend is not authorization.

## Managing roles, permissions, and grants

- New users have no roles and no contract access.
- Only actors with the matching management permission may change roles, permissions, or grants.
- A user cannot assign a role or grant contract access to themselves.
- An actor cannot grant more than they hold.
- The last administrator cannot be removed.
- Changes go through the permission-checked database functions (or admin service), not direct
  DML from the runtime role.
- Every change writes an audit row: actor, target, action, time.
- Invalidate cached permissions on every change.

## Tests required with any authorization change

- Endpoint × role matrix.
- Cross-user access by ID and by contract number returns `404`.
- Self-assignment, over-granting, and mass-assignment attempts are rejected.
- Revocation takes effect on the next request.
- Forged identity fields in body, query, and headers are ignored.

## Undecided — do not decide in code

Organization model, grant granularity (user / department / portfolio), read-all role, authentication
method, approval rules. See open decisions in `docs/security/database-security.md` §16.
