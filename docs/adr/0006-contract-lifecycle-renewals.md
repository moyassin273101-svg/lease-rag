# 0006 — Contract lifecycle: renewals and history

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-5, [ADR-0007](0007-folder-sync-microsoft-graph.md), [ADR-0008](0008-city-based-access.md) |

## Context

The project lead decided: a renewed lease gets a **new contract number**, and questions about the
history of a lease must remain answerable. The earlier design had one row per contract and no link
between a contract and its renewal, so "what was the rent before the renewal?" had no defined
answer, and a tool could mix an expired contract into an answer about the current one.

## Decision

1. **A renewal is a new contract row.** `contracts` gets a nullable self-reference
   `renews_contract_id` (foreign key to `contracts.id`). The predecessor is never deleted or
   overwritten by a renewal.
2. **Status.** `contracts.status` is one of `active`, `expired`, `renewed`, `archived`. The list
   may be refined in Phase 3. `effective_from` and `effective_to` are extracted fields with lineage
   like every other field.
3. **Linking is suggested, then confirmed.** The system suggests a link when extracted fields
   point to the same property or unit and the same tenant. The link is written only when an
   authorized user confirms it through `authz.link_renewal` (a `SECURITY DEFINER` function like the
   other `authz` functions: actor from the transaction context, permission re-checked
   (`contract:assign_city`, decided 2026-12-16, F-120), audit row in the same transaction).
   There is no automatic linking.
4. **Tools default to active contracts.** A history mode follows the renewal chain. Every
   citation shows contract number, status, and page.
5. **Access is per contract, also inside a chain.** RLS applies to each contract row on its own
   ([ADR-0008](0008-city-based-access.md)). A user may see only part of a chain; the hidden part is
   neither returned nor counted.
6. **Same source file with new content** (ADR-0007) creates a new document version under the same
   contract. The old version is kept and the contract is flagged for review.
7. **Hard deletion is a separate, audited operation** (OPEN-5). It is never triggered by the
   folder sync and never by a renewal.

## Consequences

- History questions ("previous rent", "how many times renewed") become answerable from structured
  fields along the chain.
- A wrong link would attach one tenant's history to another lease; this is why linking needs a
  person and an audit row.
- Family B tools need a status filter and a history mode; citations carry the status.
- Link suggestions depend on extracted fields. Fields read from OCR pages are unverified
  ([ADR-0009](0009-text-extraction-and-ocr-pipeline.md)), so a suggestion is never proof.
- New work in Phase 3: the self-reference, its index (CLAUDE.md rule 13), the status `CHECK`,
  `authz.link_renewal`, and test T28.
- Updated documents: `docs/security/database-security.md` §4, §10, §15;
  `docs/security/rbac-authorization.md`; architecture §2, §5.
