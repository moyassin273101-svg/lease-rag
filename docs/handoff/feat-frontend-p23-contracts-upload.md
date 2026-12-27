### P-23 frontend: contracts table, upload, upload grant — 2026-12-27
- Branch `feat/frontend-p23-contracts-upload` from `main` (d54efe2). One pull request for the
  frontend part of P-23. Changed only `frontend/`, `docs/design/frontend-api-needs.md`
  ("Used by the frontend (P-23)") and this note. No new dependency.
- Built against the contract "Contracts access and upload (P-23)" in
  `docs/design/frontend-api-needs.md`. **The backend routes do not exist on `main`**: nothing
  here was run against a real API, only against stubbed answers in Vitest.
- `/admin/contracts` (tab «كل العقود», `contract:read_details`): `GET /api/admin/contracts`
  with `q`, `city_id`, `status`, `confirmation`, `sort`, cursor pages and the server's
  `total`; every field of the item shown (the rest behind «تفاصيل»); lessee and unit marked
  «كما قُرئ من المستند»; action links by `/me` permissions.
- `/contracts`: search by `q`.
- `/uploads` (menu «رفع العقود», `contract:upload`): the form (`new` with a city: `/me`
  cities, or `GET /api/cities` with `contract:assign_city` too; `version` / `renewal` with a
  target from `scope=upload_target`), each answer of `POST /api/uploads` (202, 200, 413, 415,
  429 with `Retry-After`, 404, 403, 422 with `field`), and the caller's uploads with the five
  states, the reason texts and polling with backoff.
- Users screen: `can_upload` shown, granted, and taken away after a confirmation step.
- `api/client.ts`: `requestIdOf` exported; `onHeaders` option (for `Retry-After`).
- Tests: Vitest 384 passed (80 new: `AdminContracts.test.tsx`, `Uploads.test.tsx`,
  `P23Lists.test.tsx`); tsc (app and e2e), ESLint, `check:bundle` clean. Run twice.
- Not done:
  - the `field` codes of a `422` on the terms routes (same lines as #80; after #80 merges);
  - Playwright scenarios and axe for the new screens: they need the backend routes;
  - no development mock for the new routes (they use the API modules directly, like the
    contracts list).
- For the Architect: `q` is in the query string of a `GET` (as the contract decides); the
  `AGENTS.md` rule "user text never in URLs" has this one exception, and the page's own
  address never carries it. The contracts tab is the last admin tab, so `/admin` still opens
  the confirmation queue.
