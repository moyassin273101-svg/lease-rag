### Admin users screen (frontend) — 2026-12-23
- Branch `feat/admin-users-screen` from `main`. Changed only `frontend/` and
  `docs/design/frontend-api-needs.md` §4; no backend file, no dependency.
- Existing endpoints only: `GET /api/admin/users`, `PATCH /api/admin/users/{id}`,
  `POST /api/admin/users/{id}/password`.
- List (display name, state, cities, roles) gains a search by display name or role (client-side
  on the loaded list). Login name: not in the API answer, so neither shown nor searchable; listed
  as missing in frontend-api-needs.md §4.
- Deactivate: the confirmation now says every session ends now (true: `authz.update_user` deletes
  them). Refusals: 403 «… لا تملك الصلاحية، أو أن الحساب حسابك أنت.», 409 last user manager, 404.
- Temporary password (`user:manage` only): login-name form (checked before sending), then a
  one-time dialog (focus trapped, Escape closes) with the password, a copy button and a warning to
  deliver it privately; closing drops it (no storage, no URL, no log). Refusals: 409 login name
  taken, 403, 404, 422; a wrong-shaped answer shows no password.
- Port `AdminPort.setTemporaryPassword` (real client and development mock).
- Verification: Vitest 242 passed (each action and refusal, search, permission hiding, password
  gone after closing and absent from storage and URL); tsc and ESLint clean. E2E on compose
  project `lease-rag-e2e` (dev login): full suite 23 passed, 7 skipped; new
  `e2e/admin-users.spec.ts` (deactivate + reactivate the seed read-all reader; temporary password
  shown once, axe with the dialog open: none, gone after closing) passed 4 of 5 runs, the one
  failure the login screen's first request right after an API restart, then 3 of 3.
- Note: the API serves the development login only with `LEASE_PASSWORD_LOGIN=false`
  (`src/lease_rag/main.py`), so the spec's sign-in check with the new password runs only on a
  stack with the password login on (it is skipped on a 404).
- Open: `login_name` in the users list (frontend-api-needs.md §4).
- Gitleaks (full history) flagged the made-up test password of the first commit (`generic-api-key`,
  `Admin.test.tsx:820`, 70e0d1f). Project lead chose: `.gitleaksignore` with that one fingerprint
  (nothing else excepted) and a low-entropy test value from the next commit on.
