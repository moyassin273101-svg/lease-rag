# Lease-RAG

RAG system over ~1,000 Arabic lease contracts (PDF). Planned stack: FastAPI, PostgreSQL, pgvector.
The contracts are confidential legal documents and may contain personal data.

**Read `HANDOFF.md` first in every session** — current state, last prompt, open findings.
Other coding agents follow `AGENTS.md` (scope limits; all rules of this file apply to them).

**Current phase: Phase 7 — grounded chat with a hosted model (OpenAI-compatible), synthetic data only, local development only (P-17).**
Plan and what exists: `docs/design/phase3b-plan.md` (built on `docs/design/phase3a-plan.md`). Real contracts stay out until OPEN-7.

## Rules for this file

- This file stays under **120 lines**. It holds rules and pointers only.
- Detailed guidance lives in skills under `.claude/skills/<name>/SKILL.md`. Add or extend a skill
  instead of growing this file.
- Design decisions live in `docs/`. Do not restate them here.

## Skills — read the relevant one before working

| Working on… | Read |
|---|---|
| Roles, grants, RLS, secrets, migrations, backups, audit | `.claude/skills/database-security/SKILL.md` |
| Permissions, roles, contract access, API authorization | `.claude/skills/rbac-authorization/SKILL.md` |
| Any endpoint, query, or tool that takes an object ID | `.claude/skills/idor-prevention/SKILL.md` |
| Tables, queries, indexes, vector search performance | `.claude/skills/db-indexing/SKILL.md` |
| Branches, commits, pull requests | `.claude/skills/git-workflow/SKILL.md` |

## Design documents

- `docs/architecture/architecture-and-build-plan.md` — components, ingestion, retrieval, build phases, ARCH-n decisions
- `docs/security/database-security.md` — database security architecture, open decisions, risks
- `docs/security/rbac-authorization.md` — RBAC model, entities, API enforcement, tests
- `docs/design/phase3a-plan.md` — what Phase 3a built: roles, tables, policies, functions, tests

## Git workflow (always)

- **Every feature, fix, or document change goes on its own branch.** Never work on `main`.
- Branch names: `feat/<topic>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>`, `security/<topic>`.
- Exception: branches created by Dependabot (`dependabot/…`) are allowed; they still merge only by
  reviewed PR.
- `main` changes only by reviewed merge.
- Do not commit or push unless the user asks.
- Never commit `.env`, credentials, real contracts, or extracted contract text.

## Non-negotiable security rules

1. **Deny by default.** No access without an explicit permission AND access to the
   contract's city (or the `contract:read_all` permission).
2. **Single organization; city-based access per ADR-0008.** Do not assume every user can
   read every contract.
3. **Do not create tables or migrations** before Phase 3 of the build plan.
4. **IDOR / BOLA:** an ID or contract number is never proof of access. Every lookup is scoped to
   the authenticated user. Missing and forbidden both return `404`.
5. **Never trust the client** for user ID, role, permission, organization, or access scope.
   Identity comes from the verified server-side session only.
6. **Permission checks, not role-name checks.** No `if role == "admin"` in application code.
7. **RLS on every table with contract-derived data**: `ENABLE` and `FORCE`, explicit policies,
   transaction-local context (`set_config(..., true)`), never session-level `SET`.
8. **Embeddings and chunks are as sensitive as the contract.** Same access policy, same lineage
   (`contract_id`, page number), same deletion.
9. **Parameterized queries only.** No SQL built from request data or LLM output.
10. **The LLM never gets SQL execution or database credentials.** Predefined, validated tools only,
    running in the requesting user's context.
11. **No contract text, personal data, passwords, tokens, or connection strings in logs.**
12. **Runtime uses `lease_app` only.** Never the superuser, the owner, or the migrator role.
    Never widen a privilege to make something work.
13. **Index every foreign key and every column used in an RLS predicate.** Justify other indexes
    with a real query plan.
14. **Do not claim a control is in place** (encryption, TLS, backups) unless it was verified in the
    actual environment.
15. **The repository is public.** Never commit real contracts, extracted contract text, real
    names, IDs, phone numbers, IBANs, or any personal data — not in code, tests, fixtures, docs,
    issues, PR text, or CI logs. Tests use synthetic contracts only. Real sample PDFs live outside
    the repository.

## Before starting database or infrastructure work

Check the current phase at the top of this file. The only database is the local development
container (`compose.yaml`, synthetic data). Build what the current prompt asks for and no further
phase. Add a dependency only when the current prompt approves it by name.

## Security findings

Classify as Critical, High, Medium, Low, or Informational. Critical and High must be fixed or
accepted in writing by an authorized person before release.

## When requirements are unclear

Stop and list the question under the open decisions in `docs/security/database-security.md`
rather than choosing a business rule yourself.
