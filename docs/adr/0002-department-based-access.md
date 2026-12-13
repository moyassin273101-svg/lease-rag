# 0002 — Department-based access model

| | |
|---|---|
| Status | Superseded in part by [ADR-0008](0008-city-based-access.md) (department scope replaced by city; other decisions kept) |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-2, OPEN-3, OPEN-15, OPEN-16, [ADR-0001](0001-single-organization.md); supersedes P-02 decision D-3 (finding F-03) |

## Context

The earlier baseline used an explicit per-contract grant table (`contract_access`) because the
access granularity was unknown (OPEN-2). The project lead has now decided:

- Access is per **department**. A contract belongs to exactly **one** department. A user belongs
  to **at most one** department.
- A role may read **all** contracts (OPEN-3).
- No per-contract grants and no temporary grants are needed.

## Decision

1. **Tables.** New table `departments`. `contracts.department_id` is `NOT NULL` with a foreign key.
   `users.department_id` is nullable with a foreign key.
2. **Access rule.** A user may read a contract only if they hold the operation permission
   (RBAC, unchanged) **and** either
   - the user is active and `users.department_id` equals the contract's `department_id`, or
   - the user is active and holds the permission `contract:read_all`.

   A user with no department sees no contracts unless they hold `contract:read_all`. An inactive
   user sees nothing.
3. **Derived data.** Every contract-derived child table carries `contract_id` **and**
   `department_id`, with a composite foreign key `(contract_id, department_id)` →
   `contracts (id, department_id)` `ON UPDATE CASCADE`. `contracts` gets `UNIQUE (id, department_id)`.
   Moving a contract to another department moves all derived rows in the same transaction and takes
   effect on the next query.
4. **RLS predicate** (illustrative; final form in Phase 3):

   ```sql
   department_id = (SELECT u.department_id FROM app.users u
                    WHERE u.id = current_setting('app.user_id', true)::uuid AND u.is_active)
   OR EXISTS (SELECT 1
              FROM app.users u
              JOIN app.user_roles ur       ON ur.user_id = u.id
              JOIN app.role_permissions rp ON rp.role_id = ur.role_id
              JOIN app.permissions p       ON p.id = rp.permission_id
              WHERE u.id = current_setting('app.user_id', true)::uuid
                AND u.is_active
                AND p.code = 'contract:read_all')
   ```

   Both subqueries are uncorrelated, so they are expected to be evaluated once per statement. This
   is confirmed with `EXPLAIN` in Phase 3. The group roles get column-level `SELECT` on exactly the
   columns these lookups read. `users` and `user_roles` are RLS-protected (own rows only for these
   roles).
5. **`contract:read_all` is high-risk.** It is assigned only through the `authz` functions, every
   assignment and removal is audited, and the number of holders can be reported. Whether a second
   approver is required stays open (OPEN-15). Who holds it is OPEN-16.
6. **Per-contract and temporary grants are deferred.** `contract_access` is removed from the v1
   design. If such grants are needed later, a new ADR adds them.
7. **Indexes** (CLAUDE.md rule 13): `department_id` on `contracts` and every child table; the
   composite foreign-key columns; `users (department_id)`.

## Consequences

- Fewer rows and simpler grants than per-contract access; access follows the organization chart.
- Changing a user's department or a contract's department is an authorization change: it goes
  through the `authz` functions, is audited, and takes effect on the next query.
- `contract:read_all` becomes the most sensitive permission in the system. Its holders need review
  (OPEN-16).
- P-02 decision D-3 (column-level `SELECT` on `contract_access` and its RLS policy) is superseded.
- IDOR rules are unchanged: missing and forbidden both return `404`; a client-supplied
  `department_id` is ignored.
- Updated documents: `docs/security/database-security.md` §3, §4, §5, §6, §9, §10, §15–§17;
  `docs/security/rbac-authorization.md`; the rbac-authorization, idor-prevention,
  database-security, and db-indexing skills; `CLAUDE.md` rules 1–3.

## Addendum

- 2026-12-13 (P-04, finding F-08): a contract moves between departments **only** through
  `authz.move_contract(contract_id, target_department_id)` (`SECURITY DEFINER`, `NOLOGIN` owner,
  pinned `search_path`, `EXECUTE` only to `lease_app_rw`), which checks `contract:change_department`
  for the actor, rejects inactive actors and unknown departments, and audits in the same
  transaction; `lease_app` cannot `UPDATE contracts.department_id` — see
  [database-security.md §4](../security/database-security.md#4-database-roles-and-privileges).
- 2026-12-13 (P-08): the **department** scope is superseded by city-based access —
  [ADR-0008](0008-city-based-access.md). `departments`, `users.department_id`,
  `contracts.department_id`, and `contract:change_department` are replaced by `cities`,
  `user_cities`, `contracts.city_id`, and `contract:change_city`. The other decisions here still
  stand: RLS `ENABLE` + `FORCE`, the composite foreign key with `ON UPDATE CASCADE`,
  `contract:read_all` (read only), no per-contract or temporary grants, the `authz` functions, audit.
