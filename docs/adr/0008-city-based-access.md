# 0008 — City-based access

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-2, OPEN-3, OPEN-15, OPEN-16, OPEN-20, OPEN-21, ARCH-11; supersedes the department scope of [ADR-0002](0002-department-based-access.md); [ADR-0007](0007-folder-sync-microsoft-graph.md); findings F-24, F-27 |

## Context

The project lead decided that access is scoped by **city**, not by department: admins grant cities
to employees, and one user may hold many cities. A contract's city is the **property** city.

The Phase 1 spike measured how well that city can be read from the contract
([spike report §15](../spikes/2026-12-pdf-extraction.md#15-p-07c-label-anchored-property-city-extraction)).
Label-anchored extraction (method M5) gave exactly one city for 7 of 11 contracts, but in 2 of the
4 contracts where it could be compared with the city named inside the property sections the two
differed (finding F-27). Because the city decides who may see a contract, a wrong automatic
assignment would expose it to the wrong people.

## Decision

1. **City replaces department everywhere in the access model.** Everything else in ADR-0002 is
   kept: RLS `ENABLE` + `FORCE`; a composite foreign key `(contract_id, city_id)` →
   `contracts (id, city_id)` `ON UPDATE CASCADE` on every derived table; `contract:read_all`
   (read only); `404` for missing and forbidden alike; changes only through `authz` functions;
   audit.
2. **Tables.**
   - `cities`: the canonical list, with normalized Arabic spelling variants. Its owner is OPEN-20.
   - `user_cities (user_id, city_id)`: many-to-many. Written only through `authz.grant_city` and
     `authz.revoke_city`, which check a permission (for example `user:manage_cities`), reject
     self-grants, and audit in the same transaction.
3. **Access rule.** An active user may read a contract when the contract's city is one of the
   user's cities, or when the user holds `contract:read_all`. A user with no city sees nothing
   unless they hold `contract:read_all`.
4. **RLS predicate** (illustrative; final form in Phase 3):

   ```sql
   city_id IN (SELECT uc.city_id
               FROM app.user_cities uc
               JOIN app.users u ON u.id = uc.user_id
               WHERE uc.user_id = current_setting('app.user_id', true)::uuid
                 AND u.is_active)
   OR <the current active user holds contract:read_all>   -- SELECT policies only, as in ADR-0002
   ```

   The subqueries are uncorrelated; confirm with `EXPLAIN` in Phase 3. Indexes:
   `user_cities (user_id, city_id)` and `city_id` on `contracts` and every derived table.
5. **A new contract has no city.** `contracts.city_id` starts `NULL` (unassigned). An unassigned
   contract is visible only to holders of `contract:read_all`, to admins holding
   `contract:assign_city`, and to the service principal's ingestion branch (ADR-0007).
6. **Suggestion, then confirmation.** The system stores a city **suggestion** with its method,
   its source (text layer or OCR), and a confidence. A suggestion is never applied by itself: an
   admin confirms or corrects it through `authz.assign_contract_city` (audited). Bulk confirmation
   is supported, for the initial import in particular.
7. **Automatic assignment exists as a capability and is disabled by configuration.** It may be
   enabled only when both hold:
   - measured precision of at least 99 % on at least 100 contracts whose true property city is
     known (a labelled set kept outside the repository, OPEN-21); and
   - the three-signal rule: a single label-anchored city, the same single city from an independent
     signal, and text-layer source (not OCR).

   When enabled it may only move `NULL` → city. It never changes an existing city.
8. **Changing a city.** If re-extraction finds a different city, the contract is flagged; nothing
   changes by itself. A change goes through the audited move function: `authz.move_contract` now
   moves a contract between cities and checks `contract:change_city`.
9. **A city is never taken from a file path or a client-supplied value.**

## Consequences

- ADR-0002's department scope is superseded: `departments`, `users.department_id`,
  `contracts.department_id`, and `contract:change_department` are replaced by `cities`,
  `user_cities`, `contracts.city_id`, and `contract:change_city`. The other ADR-0002 decisions stand.
- Every contract waits in an admin queue before normal users can see it. This is the mitigation
  for F-27 and supersedes F-24.
- Users can hold several cities, so the predicate is a set membership instead of an equality.
- `city_id` is nullable while a contract is unassigned. A composite foreign key does not cascade
  from `NULL`, so how derived rows follow the first assignment is an open design point (ARCH-11).
- New permissions (examples): `contract:assign_city`, `contract:change_city`,
  `user:manage_cities`. Holders: OPEN-15.
- New open items: owner of the canonical city list (OPEN-20); the labelled set for enabling
  automatic assignment (OPEN-21).
- New tests: T24–T27, T34; department tests T5, T6, T13, T17–T21 become city tests.
- Updated documents: `docs/security/database-security.md` §3–§6, §9, §10, §14–§17;
  `docs/security/rbac-authorization.md`; architecture §1, §3, §4, §7–§9; the rbac-authorization,
  idor-prevention, database-security, and db-indexing skills; `CLAUDE.md` rules 1–2.

## Addendum

- 2026-12-13 (P-09, decision on finding F-31, ARCH-11): **reserved `UNASSIGNED` city.** This
  replaces "`contracts.city_id` starts `NULL`" in decision 5, "`NULL` → city" in decision 7, and
  the consequence about a nullable `city_id`. `contracts.city_id` is `NOT NULL`. An unassigned
  contract references a reserved system city row (for example `cities.is_system = true`, code
  `UNASSIGNED`), so the composite foreign key `(contract_id, city_id)` is always enforced and the
  first assignment is an ordinary move `UNASSIGNED` → city through the same `ON UPDATE CASCADE`
  path. The reserved city can never be granted: `authz.grant_city` rejects system cities (test
  T35). Under RLS it is visible only to holders of `contract:read_all`, to holders of
  `contract:assign_city` (`SELECT` only), and to the service principal's job-scoped branch
  ([ADR-0007](0007-folder-sync-microsoft-graph.md) addendum). Automatic assignment, if ever
  enabled, may only move `UNASSIGNED` → city, never city → city.
- 2026-12-13 (P-09, finding F-35): the choices listed under F-35 are confirmed as written; where
  fetched files are stored remains OPEN-8.
