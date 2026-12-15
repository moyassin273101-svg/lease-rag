# AGENTS.md — rules for coding agents other than Claude Code

This repository is public and holds a system for confidential lease contracts. Any coding agent
working here (for example a second agent on the frontend) follows these rules.

## Read first

1. `HANDOFF.md`: current state, last prompt, open findings.
2. `CLAUDE.md`: every rule there applies to you as well, in particular the non-negotiable
   security rules and rule 15 (no real contracts, names, IDs, phone numbers, IBANs, or any
   personal data anywhere in the repository, issues, PR text, or CI logs).
3. The skill under `.claude/skills/` that matches your task.

## Scope for frontend agents

- Work **only** under `frontend/`.
- Work only on branches named `feat/frontend-<topic>`. Never commit to `main`; `main` changes only
  by a reviewed pull request.
- **Never touch** `migrations/`, `src/`, `.github/` (CI), `compose.yaml`, `Dockerfile*`,
  `.env*`, credentials, or secrets. If a change there is needed, describe it in your pull request
  and leave it to Claude Code.
- Add a dependency only when the project lead approves it by name.
- The API is same-origin under `/api`; identity, role, permissions, and cities come from the
  server session only. Never send a user ID, role, or city from the page as proof of access.
- User text (questions, search terms) goes in request bodies, never in URLs.
- Tests use synthetic data only.

## Pull requests

- Small, focused commits; never force-push; do not merge your own pull request.
- CI (`ci-summary`) must be green. CodeRabbit comments are review input: fix them or answer them.
