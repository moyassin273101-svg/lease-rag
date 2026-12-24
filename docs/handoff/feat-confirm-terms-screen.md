### Admin screen: confirm contract dates and rent (P-21, frontend) — 2026-12-24
- Branch `feat/confirm-terms-screen` from `main`. API as documented on `origin/feat/p21-confirm-terms`
  (PR #68, not merged), `docs/design/frontend-api-needs.md` "Contract terms".
- Tab «تأكيد التواريخ والأجرة» (`/admin/terms`), shown only with `contract:confirm_terms`; the
  server enforces it.
- Queue (`GET /api/admin/terms`): «بانتظار التأكيد» or «يحتاج مراجعة»; one contract at a time.
- Editor (`GET` / `PUT /api/admin/contracts/{id}/terms`): start and end date, Hijri dates, annual
  rent. Prefilled from the confirmed values, or else from the readings. Each reading has
  «عرض صفحة N»; the page text (`GET /api/contracts/{id}/pages/{n}`, §6) is shown beside the
  form. The API has no page image, so the panel shows the page text.
- Rules: end date and rent are a value or «غير مذكور في العقد», never a silent empty value. A
  reason of 3 to 300 characters is required when a confirmed value changes; keeping the values
  after a review needs none. On 409: «تغيّر هذا العقد منذ فتحه…», the values are reloaded, and
  nothing is resent.
- Strict parsers: terms (real calendar dates, Hijri `YYYY-MM-DD`, rent ≥ 0 with at most two
  decimals, null only with its mark), readings (all five keys, page ≥ 1), queue state.
- Tests: Vitest `src/screens/Terms.test.tsx` (22; suite 269 passed); tsc and ESLint clean. Axe:
  `e2e/terms-axe.spec.ts` with every API answer mocked (queue, editor with a validation error,
  needs-review editor): none.
- Round 2 (2026-12-24): merged `origin/main` (CSS conflict: both blocks kept).
  - Version token from the #68 doc: GET terms returns `version` (opaque, 32 characters, parsed
    strictly); PUT sends it (required); sent back unchanged, never built.
  - First confirmation from the city queue: «متابعة إلى الشروط» checks city, number and link, then
    loads GET terms for the contract and opens a terms step below the row (prefilled, the page
    beside it). «تأكيد العقد مع الشروط» sends city, number, link, `terms` and `terms_version` in one
    `POST …/confirm`. Without the terms (for example GET terms refused) the contract is not
    confirmed from this screen. A 409 there (number taken, link taken, or stale terms: the body
    does not say which) reloads the terms and version and resends nothing.
  - Page panel: labelled «النص المستخرج آليًا — راجع الأصل»; one component (`PagePanel` in
    `frontend/src/screens/admin/terms.tsx`) with a fixed interface, so the planned page-image
    endpoint changes only its body. The form fields and checks are shared there too.
  - E2E `app.spec.ts` test 11 now takes the terms step and expects `terms` and `terms_version`. It
    needs the P-21 backend, so it fails on a stack without #68 (the e2e job is not required).
  - Tests: Vitest 286 passed (version round trip after a 409, pending terms step, no confirmation
    without terms, «غير مذكور في العقد» in the first confirmation); tsc and ESLint clean; axe
    (mocked API) none on the terms screen and on the pending terms step.
- Round 3 (2026-12-24): correction from the backend. No page endpoint exists today, neither text
  nor image (§6 not built, F-125). The screen no longer calls one, and `getPageText` is gone from
  the port, the client and the mock. Each reading shows its page number («المقروء آليًا: … · صفحة
  N»). `PagePanel` shows the fixed note «صورة الصفحة غير متاحة بعد — راجع ملف العقد الأصلي قبل
  التأكيد» and the pages the readings come from. It stays the one place for the page image of
  `docs/design/page-images-plan.md` (PR #71). Vitest 285 passed (no `/pages/` request in either
  form); axe (mocked) none on both screens.
- Round 4 (2026-12-24): #68 merged; main merged in. Real-API e2e `frontend/e2e/terms.spec.ts`:
  first confirmation with end date and rent «غير مذكور في العقد», correction of a confirmed value
  with a reason, 409 on a stale version (reload, one PUT only). The contract page links to
  `/admin/terms?contract=<id>` for contract:confirm_terms (the way to correct a confirmed contract).
  `app.spec.ts` test 11 no longer skips: with an empty queue it fails, unless `E2E_DB_SETUP=1`
  creates a synthetic waiting contract (`frontend/e2e/dbSetup.ts`, psql in the db container as
  `scripts/ci/ingest_smoke.sh` does) and deletes it afterwards. Local fresh stack: 30 passed,
  7 skipped (agentic/password specs that need other settings), test 11 and the 3 terms tests ran.
  Hijri check aligned to the server (years 1300 to 1599).
- Round 5 (2026-12-24): #69 was merged at e67f6d2, before round 4 was pushed; round 4 goes in
  a follow-up PR. `dbSetup.ts` now refuses unless `E2E_DB_SETUP=1` and `E2E_COMPOSE_ARGS` names
  the project `lease-rag-e2e`, and deletes only the rows it created (ID and number).
  In CI the three terms tests met 429: the admin's 120 requests a minute were spent by the
  earlier specs (CI runs the suite in 47 s). `terms.spec.ts` now waits 61 s once before its
  first test (the limit's window is fixed and at most 60 s old); it retries nothing.
  The rent tests use SYN-0007 (DAMMAM), which city_a cannot read: a rent confirmed on a city_a
  contract broke the agentic spec's "no rent in the seed" aggregate.
