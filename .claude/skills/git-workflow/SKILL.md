---
name: git-workflow
description: Branching and commit rules for Lease-RAG. Read before starting any feature, fix, or documentation change, and before committing or opening a pull request.
---

# Git workflow

## Branches

- `main` is protected. No direct work and no direct commits on it.
- Each feature, fix, or document change gets its own branch, created from an up-to-date `main`.
- One topic per branch. Unrelated changes go on a separate branch.

| Prefix | Use |
|---|---|
| `feat/` | New functionality |
| `fix/` | Bug fix |
| `docs/` | Documentation only |
| `chore/` | Tooling, configuration, dependencies |
| `security/` | Security fix or hardening |

Names are lowercase with hyphens, for example `feat/contract-upload`, `docs/database-security`.

Exception: branches created by Dependabot (`dependabot/…`) are allowed; they still merge only by
reviewed PR.

## Before starting

1. `git status` — confirm a clean tree and the current branch.
2. If on `main`, create the branch first: `git switch -c <prefix>/<topic>`.

## Commits

- Commit or push only when the user asks.
- Small, focused commits with a message that says why.
- Never commit: `.env`, credentials, connection strings, real contracts, extracted contract text,
  database dumps, or backups.
- Check `git diff --staged` for secrets before committing.

## Session notes (HANDOFF)

Every agent and every branch, the frontend agent's included (Architect, 2026-12-22):

- Write the session note to `docs/handoff/<branch>.md`: a new file, the branch name with `/`
  replaced by `-` (`feat/applied-filter-chips` → `docs/handoff/feat-applied-filter-chips.md`).
  Same content as a HANDOFF §5 entry: date, what changed, how it was verified, what is open.
- Do not edit `HANDOFF.md`, except to add a row to the §6 findings table for a NEW finding.
- A small periodic PR folds `docs/handoff/*.md` into `HANDOFF.md` §5 and deletes the folded
  files. Only that PR edits §3 and §5.
- Rules of HANDOFF apply: facts only, no secrets, contract text or personal data.

## Merging

- Merge to `main` through a reviewed pull request.
- Migrations and any change to grants, RLS policies, or role attributes need a security review.
- Destructive migrations need explicit human approval recorded in the pull request.
- Critical and High security findings block the merge unless accepted in writing.

## If a secret is committed

Treat it as exposed: rotate it immediately, then remove it from history. Removing it from the
latest commit alone is not enough.
