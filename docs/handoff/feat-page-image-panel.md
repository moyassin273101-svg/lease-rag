# feat/page-image-panel — the real page picture beside the terms (F-141, frontend)

Session note. Contract: "Page images" in `docs/design/frontend-api-needs.md` (section 6).

## What changed

- `PagePanel` (`frontend/src/screens/admin/terms.tsx`) shows the picture from
  `GET /api/contracts/{id}/pages/{n}/image`, on the terms screen and on the first confirmation
  in the city queue. It opens at the page of the first reading (form order); each reading has a
  button «اعرض الصفحة» that opens its page. Previous/next (next stops at `page_count` in the
  city queue; the terms response has no page count, so there a page past the end is a 404) and
  zoom 100–300 % in a focusable scroll region (axe `scrollable-region-focusable`).
- Only the page shown is fetched (`requestImage` in `api/client.ts`: same origin, `no-store`,
  `image/png` checked). Its object URL is revoked when the page changes and when the panel
  closes; nothing is written to storage.
- 404 → «لا توجد صورة لهذه الصفحة», never text. The old fixed note is removed.
- A 409 keeps a known `error.code`: `no_page_images` shows `PAGES_NOT_READY` on both
  confirmation routes and reloads nothing; the stale-form 409 still reloads as before.
- Port: `AdminPort.getPageImage`; the dev mock serves a gray SVG for pages 1–3, 404 after.

## e2e

- `e2e/dbSetup.ts`: the contract it creates now has a current one-page document (job, run, one
  searchable chunk, as the seed makes them) and a 1 × 1 gray PNG, so it can be confirmed.
  Deletion: test 11 renames the contract to `SYN-E2E-…`, so the earlier delete
  (`contract_number = DOC-E2E-…`) matched nothing and left the contract behind; now both numbers of
  the run match. A current document and its run reference each other (RESTRICT), so the deletes
  run with `SET LOCAL session_replication_role = replica`, followed by a check over every table
  with a foreign key to contracts; any row left rolls the transaction back.
- `getByLabel` for the date and rent fields is `exact: true`: the reading buttons' names contain
  the field label.
- Local: fresh `lease-rag-e2e` stack, 30 passed, 7 skipped (the agentic and password specs run in
  their own CI steps); a rerun of test 11 with `E2E_DB_SETUP=1` passed and left no row of its own.

## Checks

Vitest 311 passed; tsc, ESLint, `check:bundle` clean (313 after the review, below).

## Review of #80 (CodeRabbit, 2026-12-27, after merging main)

Three threads and one point in the review body; all valid, all fixed in one push.

- Stale picture (1, 2, then 1 before 2 arrived): `shown` still named page 1 with its revoked
  URL, so a broken picture stood there until the new answer. The effect's cleanup now clears
  what was shown. Test: delayed answers, 1 → 2 → 1 shows the loading text, then the new picture.
- City queue, after a stale-terms 409: the terms and their version were reloaded but the panel
  kept the picture it had (the current document may be another one). `PagePanel` is keyed by
  the terms version, so it asks for the picture again; the chosen page goes back to the first
  reading's page. The terms screen already unmounts the panel while it reloads.
- Same case, page count: the count comes from the list and is not reloaded with the terms.
  After such a 409 it is no longer shown or used (`null`: «التالية» stays enabled, a page past
  the end is a 404). Test for both: second image request, new URL, no «من ١٢».
- `e2e/dbSetup.ts` cleanup check: it looked only at columns named `contract_id`, so the
  self-reference `app.contracts.renews_contract_id` was not covered while foreign keys are
  off. It now walks every column of every foreign key that points at `app.contracts(id)`.
  The check's SQL was run read-only on the local synthetic dev database: 10 columns found,
  `renews_contract_id` among them, and a contract that is renewed is reported.
- Not from the review: `Admin.test.tsx` «creates a city … then refreshes» asserted the reload
  request in the same tick as the notice and failed in two of seven local runs; it now waits
  for the request (test only).
- Checks: Vitest 313 passed; tsc (app and e2e), ESLint clean. The e2e suite was not run again
  locally (CI runs it; CI does not use `E2E_DB_SETUP`).
