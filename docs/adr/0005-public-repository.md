# 0005 — Public repository

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision) |
| Related | Finding F-09, finding F-10, risk R18, CLAUDE.md rule 15, [ADR-0003](0003-hosted-models-with-conditions.md) |

## Context

The repository was private. GitHub Actions refused to start any CI job on the private repository
because of an account billing / spending-limit block (finding F-09), so no CI gate could run.
GitHub Actions on public repositories is not billed against the account's private-repository
minutes.

The repository holds design documents, security architecture, CI configuration, and (later)
source code. It must never hold contract data: the contracts are confidential legal documents and
contain personal data.

## Decision

The repository `github.com/moyassin273101-svg/lease-rag` is **public** from 2026-12-13.

The following safeguards apply:

1. **CLAUDE.md rule 15.** Never commit real contracts, extracted contract text, real names, IDs,
   phone numbers, IBANs, or any personal data — not in code, tests, fixtures, docs, issues, PR
   text, or CI logs. Tests use synthetic contracts only. Real sample PDFs live outside the repository.
2. **In the repository:** `.gitignore` rules for PDFs (case-insensitive) and notebooks; the
   pre-commit hook that blocks `*.pdf`, `*.ipynb`, and `.env*` files; Gitleaks over the full
   history in CI; synthetic-only test data.
3. **On GitHub, configured by the project lead:** secret scanning with push protection, private
   vulnerability reporting, approval required for workflows from fork pull requests, and branch
   protection on `main` (required check `ci-summary`). These are repository settings outside this
   repository's files; their verified state is tracked in `HANDOFF.md` §6 (finding F-12) until all
   four are in place.

## Consequences

- The design, the threat model, the security architecture, and the open findings are public.
  The design must stay secure when known to an attacker (no security through obscurity).
- Any accidental commit of contract data is **exposed permanently**: forks, clones, and caches may
  keep it, and deleting the file or rewriting history does not undo the exposure. It is treated as
  a personal-data incident.
- **Gitleaks detects secrets, not Arabic contract text.** No automated check reliably recognizes
  contract content or personal data in prose; the human review of every pull request remains the
  control for that.
- CI logs are public: no CI step may print contract data, environment dumps, or anything from
  outside the repository.
- Vulnerabilities are reported privately (`SECURITY.md`), never in public issues.
- Risk R18 is added to [database-security.md §17](../security/database-security.md#17-risks-identified).
- The architecture Phase 1 spike reads real sample PDFs only from a folder outside the repository;
  its report in the repository holds aggregate numbers only.
