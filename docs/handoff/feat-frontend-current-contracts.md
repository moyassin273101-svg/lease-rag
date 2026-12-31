# 2026-12-31 — frontend: current contracts, the archive tab and the status everywhere

Branch `feat/frontend-current-contracts`, from `main` at `932ef26`. Contract:
`docs/design/bulk-import-design.md` 5.0, 5.1, 6.2 and 8.2 ("Added while part 1 was built").
`origin/feat/chat-current-contracts` (the backend, which brings `feat/deployment-package`, #97) is
merged into this branch, so the diff shows both until they are on `main`.

## What changed

- **Readers' list and administrators' table:** open on «العقود السارية» (`view=current`), with
  «الأرشيف» (`view=archive`), and «العقود القادمة» only when `view=upcoming` returns a contract (asked
  with `limit=1`). A search that finds nothing names the other view that has a match. In the
  administrators' table a chosen status opens the view that holds it.
- **Status:** `not_started` is «يبدأ في <التاريخ>», or «لم يبدأ بعد» where the answer has no start date.
  A status this build does not know is «حالة غير معروفة» everywhere and breaks nothing.
- **The gap:** `expired` with `renewal_confirmed` reads «منتهي» and «يبدأ التجديد في <التاريخ>» with
  `renewed_by.starts_on`, else «يوجد تجديد مؤكد»; also when the caller cannot read the renewal.
- **End date unknown:** marked on both lists and on the contract page, with the filter «تاريخ النهاية
  غير معروف فقط» (`end_unknown=true`) on both lists. A confirmed "not stated" keeps
  its own text in the administrators' table.
- **Search:** sends `status`, `active` at first; each result shows its status.
- **Chat:** the status is beside the number in every source, also in saved conversations, with a
  sentence that it is the status now and not the one of the answer's date.
- **Archive flag:** «عقد مخفي» on the contract page, in the table and in the upload message.
- **Upload target:** a contract with `renewal_confirmed` is not offered for another renewal, also while its
  status is still `active`.
- **Parsers:** an unknown extra key is ignored: not shown, its value not logged. A missing or wrongly
  typed required field is still an error. Use `hasKeys` in `src/api/client.ts` for new answers.
- **e2e guard:** every context that `app.spec.ts`, `p23.spec.ts` and `uploads.spec.ts` open
  themselves now aborts and reports requests that leave localhost.

## Verified on the combined code (disposable local stack)

- Unit tests 596, type check and lint.
- Real e2e: the main suite, scenario 34 (new, `e2e/current-contracts.spec.ts`: views and search
  status), agentic results, uploads and the password login. The stubbed e2e with axe.
- Two expectations were outdated and changed, both as the contract says: 32 (the added sentence about
  the status beside a source) and the agentic count (`by_status` has `not_started`).
- Only with a stubbed API, because the seed has no such contract: an upcoming contract, a renewal
  with a confirmed start, a renewal the caller cannot read, a match for `end_unknown`.

## Open

- The readers' list does not say that a person confirmed "end not stated": such a contract still
  reads «تاريخ النهاية غير معروف» there, while the filter leaves it out. It needs a field.
- #98 stays a draft until the backend's PR is open and reviewed; it merges directly after it.
