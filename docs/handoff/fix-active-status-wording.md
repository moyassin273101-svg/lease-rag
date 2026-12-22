### «ساري» for the active status (frontend, follow-up to #53) — 2026-12-22
- Branch `fix/active-status-wording` from `main`. Changed only `frontend/src/components/ChatResults.tsx`,
  `ChatResults.test.tsx` and one line of `docs/design/frontend-api-needs.md` §5.
- The applied-filter chip took «نشط» for `active`; it now takes its active, expired and renewed
  labels from `STATUS_LABELS`, the map of the table's status badges, so both read «ساري».
  The users screen's «نشط» (a user account, not a contract) is unchanged.
- Verification: Vitest 230 passed; tsc, ESLint and `scripts/ci/check_docs.py` pass.
- Process: this note follows the per-branch rule of #57; the earlier HANDOFF line of this PR was
  removed, so the PR leaves `HANDOFF.md` untouched.
- Open: nothing.
