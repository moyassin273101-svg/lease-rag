# 2026-12-31 — frontend: current contracts, the archive tab and the status everywhere

Branch `feat/frontend-current-contracts`, from `main` at `932ef26`. Contract:
`docs/design/bulk-import-design.md` 5.0, 5.1, 6.2, 8.2, read on `origin/docs/bulk-import-design`
at `57ab174` (not merged here). Built against a stubbed API; the backend is built in parallel.

## What changed

- **Readers' list and administrators' table:** open on «العقود السارية» (`view=current`), with
  «الأرشيف» (`view=archive`), and «العقود القادمة» only when `view=upcoming` returns a contract (asked
  with `limit=1`). A search that finds nothing names the other view that has a match. In the
  administrators' table a chosen status opens the view that holds it.
- **Status:** `not_started` is «يبدأ في <التاريخ>», or «لم يبدأ بعد» where the answer has no start date.
  A status this build does not know is «حالة غير معروفة» everywhere and breaks nothing.
- **The gap:** an `expired` contract with `renewed_by` reads «منتهي», «يوجد تجديد مؤكد» and the number.
- **End date unknown:** marked on both lists and on the contract page. A confirmed "not stated" keeps
  its own text in the administrators' table.
- **Search:** sends `status`, `active` at first; each result shows its status.
- **Chat:** the status is beside the number in every source, also in saved conversations, with a
  sentence that it is the status now and not the one of the answer's date.
- **Archive flag:** «عقد مخفي» on the contract page, in the table and in the upload message.
- **Upload target:** a contract with `renewed_by` is not offered for another renewal, also while its
  status is still `active`.
- **e2e guard:** every context that `app.spec.ts`, `p23.spec.ts` and `uploads.spec.ts` open
  themselves now aborts and reports requests that leave localhost.

## Not built, because the contract names no field

1. **The filter for "end date unknown":** no query parameter is named. Filtering the loaded page in
   the browser would hide matches on later pages, so nothing was built.
2. **The start date of the renewal in a gap:** no field is named. The text with the date exists and is
   tested (`ConfirmedRenewal`); no answer feeds it yet.
3. **A confirmed renewal the caller cannot read:** `renewed_by` is `null` then, so nothing says that a
   renewal is confirmed. The contract reads «منتهي» only.

## Names taken from the contract's own words, to be confirmed by the backend

4. `view` on `GET /api/admin/contracts` (8.2 names it for `GET /api/contracts` only), combined with
   the existing filters.
5. `status` in the body of `POST /api/search`, with the values of `search_passages`.
6. `status` as the key on search results, `citations` and stored citations. It is optional here.
7. `renewed_by` is filled as soon as the renewal is confirmed, also before it starts.
8. Search results and citations have no start date, so `not_started` has no date there. Is one coming?

## Verified

Unit tests, type check and lint; the stubbed e2e with axe, keyboard, right-to-left order and a
360-pixel screen. The guard changes in the three older specs are type-checked only: those specs need
the full stack and were not run here.

## Open

- The real e2e. Until the backend is merged the real API does not know `view` or the search's
  `status`, so the scenarios on the real lists and the search are expected to fail in CI.
- When it is merged, `p23.spec.ts` 19 and 21 should pick their contracts from `view=current`.
