### P-23 frontend, the rest: the administrator's decision on uploads — 2026-12-28
- Branch `feat/frontend-p23-upload-decisions` from `main` (9b852ee, with #83). One draft pull
  request. Changed only `frontend/`, `docs/design/frontend-api-needs.md` ("Deciding an upload —
  used by the frontend") and this note. No new dependency.
- Built against the final contract "Deciding an upload" on `origin/feat/p23-uploads` (read only,
  not merged). **Those routes are not on `main`**: nothing here ran against a real API, only
  against stubbed answers (Vitest, and Playwright with axe and keyboard).
- `/admin/uploads` (tab «الملفات المرفوعة», `contract:assign_city`): the waiting uploads
  (oldest first) or every upload (newest first), cursor pages.
  - A `version`: the single item is read when opened; its readings beside the confirmed values
    and the showroom name, a mark on each value that differs, and the pages of the UPLOADED
    document from the upload's own image route. Accept sends `{"current_version": n}` as shown.
  - Reject (any kind): the closed list of six reasons, then a confirmation step; the body is
    `{"reason": code}`.
  - `409 conflict`: the item is loaded again, nothing is resent. `409 no_page_images`: its own
    text, nothing reloaded, nothing resent. A waiting version not above the current one, or one
    without page images, offers reject only.
  - `new` / `renewal`: a link to `/admin/pending?contract=…&city=…[&renews=…]` (IDs only, each
    checked). The confirmation shows that contract first, city and renewed contract filled and
    changeable, with a note.
- Upload screen: `408 upload_timeout`, `page_image_too_large`, `upload_again`; the text of
  `rejected_by_admin` says the file may be uploaded again. Versions list: `awaiting_decision`
  and `rejected`.
- `PagePanel` takes either a contract (as before) or a page source; the uploads screen passes
  the upload's image route. Upload labels moved to `screens/uploadTexts.ts` for both screens.
- The test left out of #83 is in: a `422` on the first confirmation keeps what was typed while
  the answer was on its way (fails without the functional `setStep`, checked by undoing it).
- Found by axe and fixed: the row button's accessible name did not begin with its visible text
  (WCAG 2.5.3 `label-content-name-mismatch`); it is now «فتح للقرار: الملف N، …».
- Checks: Vitest 481 passed (49 new; `AdminUploads.test.tsx` 38); tsc (app and e2e), ESLint
  clean; Playwright stubbed specs 8 passed (2 new scenarios in
  `e2e/p23-decisions-stubbed.spec.ts`; axe WCAG 2.1 A/AA at every state, keyboard only, no
  unexpected request).
- Not done, waits for the lead's word that the backend's pull request is merged:
  - the real end-to-end scenarios for `/admin/uploads`;
  - `/admin/uploads` in the admin-tabs scan of `e2e/a11y.spec.ts` (the route answers 404 today);
  - removing the stub of the `GET /api/uploads` `404` in scenario 22 of `e2e/p23.spec.ts`.
- Accepted for now (lead, 2026-12-28): until part 2 is on `main`, `POST` and `GET /api/uploads`
  answer `404` and the upload screen tells an administrator «لا تملك صلاحية». The new tab
  likewise shows «لا تملك صلاحية القرار في الملفات المرفوعة» on a real API until then.
- For the Architect:
  - The link to the confirmation carries three IDs in the page address (precedent:
    `/admin/terms?contract=<id>`); no user text.
  - A contract opened from an upload that is not in the first 20 of the waiting list is not
    fetched on its own (there is no single-item route for a waiting contract); the screen says
    to press «عرض المزيد».
  - In the development server only, React StrictMode mounts twice, so opening a version asks
    for the single item twice (the first is aborted); a production build asks once.

### Second round, after the Architect's reading — 2026-12-28
- Three changes in one push; the pull request stays a draft. Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` (the frontend's own notes) and this note.
- **Pages for `new` and `renewal`**: the decision panel shows the uploaded document from the
  upload's own image route for every kind, so nothing is rejected unseen. One request for the
  page shown, none for the others; with `has_page_images` false it says so and asks for none.
- **One ID in the link**: `/admin/pending?upload=<id>` replaces `contract`, `city`, `renews`.
  The confirmation reads `GET /api/admin/uploads/{id}` once and takes the waiting contract, the
  city and the target from the answer; the target's contract number is shown beside the renewal
  field (and described to assistive technology). Both values stay changeable. A `404`, a bad
  ID, a failed read, or an upload that no longer waits: a plain message and nothing prefilled.
  The old three parameters are ignored. After the confirmation the address is cleared.
- **Target picker**: for a renewal, a contract with status `renewed` shows «مجدد من قبل» and
  cannot be chosen; for a new version it can. Switching version → renewal clears such a
  target. Display only.
- Checks: Vitest 496 passed; tsc (app and e2e), ESLint clean; Playwright stubbed specs 10
  passed (axe and keyboard for the three changes).
- The first-20 limit with «عرض المزيد» is accepted for now (lead, 2026-12-28).
- Still waiting for the lead's word that #88 is merged: the real end-to-end scenarios, the tab
  in `e2e/a11y.spec.ts`, and removing the stub in scenario 22.
- For the Architect: the confirmation's read of the single item is audited, once per visit
  from an upload (twice in the development server only, where React StrictMode mounts twice).

### Third round, the real end to end after #88 — 2026-12-29
- `main` (with #88) merged into the branch, no conflict. Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` (the frontend's own notes) and this note.
- **`e2e/uploads.spec.ts`**, scenarios 25 to 29, against the real API and the real mover,
  sandboxes and loader, `LEASE_UPLOAD_SCAN=off`, four synthetic PDFs generated outside the
  repository (seed 2323):
  - 25: a city user gets neither the tab, the screen nor the data (`403`/`404` on the admin
    routes); an uploader cannot name another city's contract (no match in the picker, `404`
    from `POST /api/uploads` for `version` and `renewal`, nothing stored).
  - 26: a version: the reader keeps the old page picture and sees the notice until the
    administrator accepts; after it the picture is another one and the notice is gone; the
    uploader reads nothing of the admin routes for their own upload.
  - 27: a version rejected with `wrong_document`: the uploader sees «مرفوض» and
    `rejected_by_admin` only, and no answer of their routes names the reason; the same file is
    then accepted again (`202`, a new upload); the reader's document does not change.
  - 28: a new contract confirmed from the prefilled screen in the uploader's city.
  - 29: a renewal confirmed from the prefilled screen (target's ID and number from the server);
    the old contract becomes renewed and is then not selectable for another renewal.
- The spec is skipped without `E2E_UPLOADS=1` and `E2E_UPLOAD_PDFS`: **CI does not run it**,
  because the e2e job starts no `ingest` profile. It is named to run last: after an accepted
  version the server marks the contract's dates unconfirmed, and `unconfirmed-dates.spec.ts`
  expects a seed without such dates (seen once, with the earlier file name).
- Scenario 22: the stub of `GET /api/uploads` is removed; the real route is asserted. The
  admin scan of `e2e/a11y.spec.ts` covers `/admin/uploads`.
- Run on my own stack (project `lease-rag-e2e`, own image tags built from this branch, own
  ports, removed afterwards): the whole suite on a fresh stack, 49 passed, 7 skipped (chat
  model and password login, as before), 0 failed. Vitest 496 passed; tsc, ESLint clean.
- For the lead: running scenarios 25 to 29 in CI needs the `ingest` services in the e2e job
  (`.github/workflows/ci.yml`, not the frontend's file) and four generated PDFs.

### Review round (CodeRabbit) — 2026-12-29
- #89 marked ready after CI was green; one review, four threads (1 Major, 3 Minor), all valid,
  fixed in one push and answered:
  - (Major) the confirmation kept the answer of an earlier visit to the same upload: coming
    back to `?upload=<id>` showed the old values at once, and a row kept the uploader's values
    after the address stopped naming the upload. The answer now belongs to one visit (asked
    again, rows wait for it), and the row of the upload starts over when the address changes.
  - while a decision is on its way no other upload can be opened and the filter waits, so the
    answer closes its own panel and never one opened after it was sent;
  - a filter change during «عرض المزيد» left that button disabled for the new list;
  - `e2e/uploads.spec.ts`: the cleanup no longer assumes the sessions exist when the setup
    was skipped, and closes both even when one step fails.
- Three new Vitest tests, each seen to fail without its fix. Vitest 500 passed (three runs);
  tsc, ESLint clean; the whole Playwright suite on a fresh stack of my own: 49 passed,
  7 skipped, 0 failed (scenarios 25 to 29 included). The stack was removed afterwards.
