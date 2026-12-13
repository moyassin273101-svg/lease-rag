# 0001 — Single organization

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-1, [ADR-0002](0002-department-based-access.md) |

## Context

The database design waited on whether the system serves one organization or several
([database-security.md §3](../security/database-security.md#3-authorization-and-isolation-model),
OPEN-1). A multi-tenant design needs an `organization_id` on every table and in every RLS policy,
and adding it to populated, RLS-protected tables later is expensive and error-prone.

## Decision

Lease-RAG serves **one organization**. There is no tenant model: no `organization_id` column, no
tenant context, and no cross-organization tests. Isolation inside the organization is by
department ([ADR-0002](0002-department-based-access.md)).

## Consequences

- Business keys such as `contracts.contract_number` are unique across the whole database.
- RLS policies carry no organization predicate; the department predicate (ADR-0002) is the boundary.
- If a second organization is ever added, a new ADR supersedes this one and the schema gains an
  organization scope through a reviewed migration with a security review.
- Rule 5 in `CLAUDE.md` (never trust the client for organization or scope) still applies.

## Addendum

- 2026-12-13 (P-08): isolation inside the organization is now by **city**, not department —
  [ADR-0008](0008-city-based-access.md). The single-organization decision is unchanged.
