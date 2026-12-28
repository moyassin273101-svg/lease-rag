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

### Third round, after backend part 1 (#84) merged — 2026-12-27
- `main` (with #84, migration 0036) merged into the branch; no conflict. Pull request 83 stays
  a draft until backend part 2 is merged.
- `e2e/p23.spec.ts`, scenarios 19 to 24, against the real API: the full contracts table as the
  administrator (the server's total, `q`, the city filter, `422` for an unknown parameter); a
  city user gets neither the tab nor the table (`403` from the API, and the page does not
  ask); the search on the reader list returns nothing for a contract of another city; the
  upload grant given to city user A through the screen, used in A's own session for the
  target picker (a contract of city B is no target; the cities offered are exactly those of
  `/me`), then taken away after the confirmation step; A's next session has neither the
  permission nor the screen. The scenario puts the seed user back in `finally`.
- Limit of the seed: no user holds `contract:read_details` with only some cities, so "a city
  user must not see another city" is shown on the table by the refusal, and on the search and
  the target picker by the data. The backend tests cover the table's city scope.
- `GET /api/uploads` is part 2: scenario 22 stubs that one answer (an empty list) only while
  the real route answers `404`, so the form shows. Remove nothing later: the stub switches
  itself off once the route exists.
- Users screen: an administrator whose `can_upload` is `false` shows «الرفع ضمن دور مسؤول
  النظام» in place of «لا», with no grant button (the lead's instruction; `can_upload`
  reports the uploader role only).
- Ran on a separate stack, never the development stack: compose project `lease-rag-e2e`
  (database on 55432, API on 8010, images `lease-rag-e2e-api:local` built from this branch
  and `lease-rag-e2e-embedder:local`), fresh volume, migrations to 0036, the seed, the fake
  chat model; removed afterwards with `down -v` for that project only. Whole suite there: 40
  passed, 7 skipped (the agentic and password specs, which have their own CI steps).
- Waiting for the lead: backend PR 2 merged, then upload and its status list against the
  real API, the reason text for a page picture that is too large, mark #83 ready, and ask for
  the CodeRabbit review once.

## Fourth round — the e2e job failed on CI (2026-12-28)

- CI run 52117080983 on `d35f087`: scenarios 19 and 22 of `e2e/p23.spec.ts` failed. Two
  different causes.
- **Scenario 22** (a race in the test, fixed): the options of the city list were read with
  `allInnerTexts`, which does not wait; the route had not rendered yet and the list was empty.
  Same message locally at 8x CPU throttling, 3 of 3; it passed on a rerun of the same commit
  on CI. It now waits for the number of options the session reports. Scenario 21 waits for the
  rows of the answer before it reads their cities.
- **Scenario 19** (the general limit of the API, NOT fixed here): the administrator of the
  seed reaches `rate_limit_api_per_minute` (120 requests per user in a fixed window of 60
  seconds, `src/lease_rag/api/deps.py`) while the suite runs, and the table's request is
  answered `429`. Evidence: the request log the spec now prints on a failure (CI run
  52240713101: `/api/admin/contracts [limit,city_id] 429 length=116`); the same on the
  separate stack, where 118 requests of `/api/me` in a row bring the `429` with `Retry-After`.
  The run passed locally before only because that machine was slower, so the window had
  turned over. The compose file passes no variable for this limit, so the test stack cannot
  raise it without a change to `compose.yaml` and the e2e job: the lead's scope.
- **A defect of the application behind the 30 seconds** (fixed): `api/client.ts` returned on a
  `401`, `403` or `429` without reading or ending the body, and the browser then kept the
  request open; Playwright waited for a body that never ended. `release()` now ends every
  answer whose body was not read (the generic call, page pictures, the upload). Unit test
  `src/api/client.test.ts` fails without the change. With it the scenario fails in 4 seconds
  with «/api/admin/contracts answered: expected 200, received 429».
- The spec checks the status before it reads a body, and on a failure prints what the page
  asked and how each request ended (paths, statuses, names of parameters; no values, no
  bodies), because CI keeps no trace.
- No timeout raised, no retry added, no test skipped. The e2e job stays red on scenario 19
  (and on whatever the administrator does next in the same window) until the limit of the
  test stack is raised.
- #86 was still open when this was written; the update from main and the full rerun wait for
  it. The upload contract will change (reason code `upload_again`, an administrator's screen
  to accept, correct or reject an upload): nothing built, waiting for the exact contract.

## Fifth round — the limit of the test stack, update from main (2026-12-28)

- By the lead's instruction, with this exact scope, two files outside `frontend/`:
  - `compose.yaml`: the `api` service gets `LEASE_RATE_LIMIT_API_PER_MINUTE`, default 120, beside
    the search limit. No default changed anywhere (`config.py`, `.env.example` untouched).
  - `.github/workflows/ci.yml`, e2e job only: `LEASE_RATE_LIMIT_API_PER_MINUTE: "1000"` as job
    `env`, with the reason in a comment; it reaches every start of the `api` in that job.
- Kept as tests of the `429` (Vitest): `AdminContracts.test.tsx` (the full contracts table shows
  «حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.», no rows, no retry of its own, and shows the rows
  when the filters are applied again) and `App.test.tsx` (the reader list shows «طلبات كثيرة. حاول
  مرة أخرى بعد قليل.» and recovers on the next search). No screen changed.
- `main` (with #86 and #87, dependency updates) merged into the branch; no conflict.
- Checks: Vitest 422 passed; ESLint, tsc clean.
- Whole Playwright suite on the separate stack (compose project `lease-rag-e2e`, database on
  55432, API on 8010, API image `lease-rag-e2e-api:local` built from this branch; the embedder
  image is the local `lease-rag-embedder:local` under the tag `lease-rag-e2e-embedder:local`, not
  rebuilt), fresh volume, limit 1000, fake chat model:
  - fresh stack, run 1: 40 passed, 7 skipped (agentic and password specs: own CI steps);
  - same stack again at once, without the database setup: 39 passed, scenario 11 failed by its
    own rule (the one waiting contract of the seed was used by run 1; it asks for a fresh stack
    or `E2E_DB_SETUP=1`);
  - stack removed and created again, run 1: 40 passed, 7 skipped; run 2 at once on that stack
    with `E2E_DB_SETUP=1 E2E_COMPOSE_ARGS="-p lease-rag-e2e"`: 40 passed, 7 skipped.
  - No `429` in the API log of any run (1,357 requests in the last two runs together).
  - Stack removed afterwards with `down -v` for that project only.
- CI: see the pull request checks. #83 stays a draft.
- Waiting for the lead: the exact contract of the administrator's upload decision, from the
  backend branch `feat/p23-uploads`. Nothing of it is built.

## Sixth round — ready, the CodeRabbit review (2026-12-28)

- The lead's change of plan: #83 is finished now, without the backend's part 2. Marked ready;
  CodeRabbit reviewed it once (13 threads: 2 Major, 11 Minor, and one note on a document). All
  were valid against the code and are fixed in one push; every thread is answered.
- The upload screen got these fixes of defects and nothing of the new contract (reason codes,
  `408`, the administrator's decision: the next pull request):
  - a target picked earlier is cleared when the kind goes to a new contract, so a contract
    that is no longer shown is never sent (Major);
  - the abort signal exists before the file is read: a form removed meanwhile sends nothing;
  - an upload accepted before the first list answer arrived stays in the list;
  - a poll is dropped while a further page loads; the `Retry-After` of a further page and of
    a `429` on a poll hold the next poll; a `403` on a further page removes form and list;
  - with more than 100 uploads shown, a poll follows the cursor (pages of 100) only until an
    upload that can still move is answered. Those page requests of one poll follow each other
    without the pause; the largest `Retry-After` of the round holds the next poll.
- Other fixes: scenario 24 targets a user that exists and expects `403`, then checks as the
  administrator that nothing changed (Major); a further page of the reader list is dropped
  after a new search; a further page of the full table is ended when the table is left (a late
  `401` no longer ends a newer session); a `422` on the first confirmation keeps what was typed
  while the answer was on its way; taking the upload grant from an administrator says that the
  administrator role still uploads; the design note on the test stack's limit says what is
  built.
- `ApiResult` `limited` may carry `retryAfter` (seconds), set only by `fetchUploads`.
- Tests: Vitest 432 passed (10 new; three of them checked to fail without their fix). No test
  for the `422` draft fix (one functional state update). ESLint, tsc clean. Whole Playwright
  suite on a fresh separate stack (`lease-rag-e2e`, limit 1000): 40 passed, 7 skipped, no
  `429`; stack removed.
- Next, after #83 is merged: one new draft pull request for the rest of P-23, against the
  final contract on `origin/feat/p23-uploads` (read there, not merged).
