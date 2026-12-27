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

## Pull requests (Architect, 2026-12-27)

- **At most one open pull request per agent.** Finish it, or have it merged, before the next.
- **No documents-only pull request.** Designs, ADRs, session notes and fixes of Low or Medium
  severity go into the next feature pull request, as separate commits. For a design review,
  push the branch **without** a pull request and tell the project lead.
- Exception: a **Critical or High security fix** gets its own pull request at once.
- Open a pull request as a **draft**. Mark it ready only when the tests, CI and the session
  note are done.
- Collect the fixes of a review (CodeRabbit included) into **one push**, not one push per
  comment. CodeRabbit reviews a pull request once when it becomes ready; it does not review
  every later push (`auto_incremental_review: false` in `.coderabbit.yaml`).
- Reports and investigations never get a pull request: they go into the final report.
- Do not mix unrelated features in one pull request.
- Not settled yet (review of #84): the periodic pull request that folds the session notes into
  `HANDOFF.md` (above) is documents-only. Until the Architect decides whether it is an
  exception or moves into a feature pull request, it is opened only when the project lead
  asks for it.

## Merging

- Merge to `main` through a reviewed pull request.
- Migrations and any change to grants, RLS policies, or role attributes need a security review.
- Destructive migrations need explicit human approval recorded in the pull request.
- Critical and High security findings block the merge unless accepted in writing.

## If a secret is committed

Treat it as exposed: rotate it immediately, then remove it from history. Removing it from the
latest commit alone is not enough.
