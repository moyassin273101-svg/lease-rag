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
- Not done (see the second round below for the first two):
  - the `field` codes of a `422` on the terms routes (same lines as #80; after #80 merges);
  - Playwright scenarios and axe for the new screens: they need the backend routes;
  - no development mock for the new routes (they use the API modules directly, like the
    contracts list).
- For the Architect: `q` is in the query string of a `GET` (as the contract decides); the
  `AGENTS.md` rule "user text never in URLs" has this one exception, and the page's own
  address never carries it. The contracts tab is the last admin tab, so `/admin` still opens
  the confirmation queue.

### Second round, after #80 merged — 2026-12-27
- `main` (with #80, page images) merged into the branch; no conflict. Pull request 83 stays a
  draft. Changed `frontend/`, `AGENTS.md` (by the lead's instruction),
  `docs/design/frontend-api-needs.md` and this note. No new dependency.
- Field codes of a `422` on `PUT …/terms` and `POST …/pending/{id}/confirm`: the client keeps
  only `error.details[].field` (a short lowercase code); each code shows our own message beside
  its field (terms fields; on the city queue also city, number and the renewal link). Codes
  with no field on the form (`version`, `terms`, an unknown code) keep the general message.
- Page panel: «إعادة المحاولة» after a failed or limited load; none after a `404`. Focus moves
  to the page view when the button leaves.
- `ChatScreen.cancel()`: the two state updaters are pure now (the question was passed from one
  updater to the other through a local variable). No note named this cleanup; this is my
  reading of "the small cancel() cleanup". Behaviour and its tests are unchanged.
- `e2e/p23-stubbed.spec.ts`: axe (WCAG 2.1 A and AA, no violation of any impact) and
  keyboard-only use of `/admin/contracts`, `/uploads`, the upload grant on `/admin/users`, and
  the search on `/contracts`, every `/api` answer stubbed with the documented shapes; a request
  no scenario expects fails it; the address of the page is checked to stay free of `q`.
- `AGENTS.md`: the accepted `q` exception to "user text never in URLs".
- Checks: see the pull request. The stubbed browser scenarios ran locally against the Vite dev
  server only (no backend). **Nothing was run against a real API yet.**
- Waiting for the lead:
  - backend PR 1 merged: real-API runs and e2e for the contracts table, `q`, the target
    picker and `can_upload`, with a city user who must not see another city;
  - backend PR 2 merged: the same for upload and its status list, and a text for the reason
    code of a page picture that is too large, as the contract names it;
  - then mark #83 ready and ask for the CodeRabbit review once.
