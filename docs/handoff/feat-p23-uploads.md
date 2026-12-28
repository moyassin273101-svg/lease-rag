### P-23 uploads: design corrections and build, steps 1 to 4 — 2026-12-28

- Branch `feat/p23-uploads`. No pull request yet: it is opened after #85 is merged.
- **Design** (`docs/design/p23-uploads-design.md`): the four corrections of the second review
  are written in (section 10); section 11 lists where the code differs from the earlier text
  (store name `<sha256>.pdf`, a duplicate keeps its store copy, the API's functions are in
  `authz`, the `Retry-After` values). The contract for the frontend is in
  `docs/design/frontend-api-needs.md`.
- **Migration `0037_uploads.destructive.sql`**, for the lead's approval. Three drops, each
  replaced in the same transaction:
  1. constraint `contract_documents_content_sha256_key` → unique index
     `contract_documents_live_sha256_key` over documents that are not rejected;
  2. index `ingestion_jobs_open_sha256_key` → `ingestion_jobs_open_document_key` (one open job
     per document);
  3. check `ingestion_jobs_kind_check` → the same check with the kind `upload` added.
- **Built:** table `app.uploads` (RLS; read through functions only, see the second note); 13 functions in `authz` and 4 in
  `ingest`; the login `lease_mover` (three functions, no table); the upload route with a
  streaming reader (`python-multipart`, approved by name) that holds no database connection
  while the body is read; the user's own list; the administrator's list, detail, page image,
  accept and reject; the mover (`lease_rag.ingestion.mover`); compose services `mover`, `clamd`
  and `clamav-update`, the internal network `scan` and the volume `lease-rag-quarantine`.
- **The four corrections, as tested:** a rejected document does not block its bytes, an
  archived contract's file still is a duplicate; the administrator reads the waiting version's
  page images and readings, and accept answers `no_page_images` while a page has none;
  `newer_version_pending` is raised by a waiting version and never by a rejected one; accept
  refuses a version lower than the current one (`not_newer`), a lower waiting version stays
  waiting after a higher one is accepted and can then only be rejected; a reprocess and a
  page-image backfill never make a waiting or rejected version current.
- **Verified** on the branch's own test database (compose project `lease-rag-p23`, synthetic
  data): the whole suite (result in the pull request text); `ruff`, `mypy`,
  `scripts/ci/check_docs.py`. Measurement with 1,010 synthetic contracts: the admin table
  p95 83 ms with `authz.renewed_contracts()` against 721 ms with `authz.is_renewed` per row.
- **Not verified:**
  - The real clamd. The image `clamav/clamav:1.5.5_base`, digest
    `sha256:ee425afd8686954aa1cb6588d92d38ede7b26323e8a1c16b4a9fa1d05032463a`, is pinned in
    `compose.yaml` and was **not pulled**. Only a fake clamd socket was tested. Its user name,
    its start with a read-only root and `docker/clamav/clamd.conf` are untested. No EICAR
    test, no memory measurement. F-140 stays open.
  - `scripts/dev/add-mover-role.sh` (for a database created before P-23) was not run.
  - The compose stack with the new services was not started; the images were not rebuilt.
  - CI has not run on this branch (no pull request yet).
- **Open from section 8 of the design:** the real clamd container (second half of step 4),
  the end-to-end run on the compose stack and the restore case (step 5), the load test
  (step 6). The VM size for clamd: the lead decides after the measurement.
- New findings: F-142, F-143 (`HANDOFF.md` §6).

### P-23 uploads: review fixes, ClamAV postponed, step 5 — 2026-12-28 (second session)

- **Decision of the project lead:** the real ClamAV is postponed. The image is not pulled and
  the `clamd` service never ran. The development stack runs with `LEASE_UPLOAD_SCAN=off`
  (`init-env` writes it into `.env.dev`); the mover still refuses `off` outside development
  (tested). F-140 stays open and blocks real data. Approved: the three drops of 0037, F-142
  (`ANALYZE`), the differences of design section 11.
- **Review fixes** (design section 11 has the rules):
  1. (Medium) One file no longer stops the pass. A scan without a verdict is followed by a
     second status question; if the scanner answers, only that file is skipped, and the third
     such scan rejects it as `damaged` (`scanner_code: scan_failed`). An I/O or database
     error of one file is skipped the same way and ends as `upload_again` after three tries.
     A scanner that does not answer, old signatures, a full disk or a store that cannot be
     written still block the pass; a lost database connection ends the process. Each case
     has a test with the fake scanner (`tests/db/test_mover.py`).
  2. (Low) `lease_app_rw` has no grant and no policy on `app.uploads` (131 policies).
  3. (Low) `authz.request_reprocess`: the highest version only when it has no current run
     or its last finished job failed, otherwise the current version.
  4. (Low) A health check on the `clamd` service (`PING` over its port). Not run.
  0037 was edited for 2 and 3: it is not merged yet, so no merged migration changed.
- **F-142:** `refresh_statistics` (`ANALYZE` as the owner role) in the load generator and
  the two backfill tools; the step is in the deployment plan (8.3, 12, the rebuild runbook).
- **Step 5, end to end** on a separate compose stack (project `lease-rag-p23e2e`, the
  branch's images under their own tags, scan off, synthetic files, removed afterwards):
  33 checks in the main run, 31 passed (the 2 that failed: below); the restore case, 4 of 4.
  New upload → mover → loader → page pictures → confirmed with the existing
  route; a version: readers keep the old version with the notice, a stale accept is `409`,
  accept makes it current; a scanned version (OCR) rejected, the uploader sees
  `rejected_by_admin` only, the same file uploaded again is accepted and then made current;
  a renewal confirmed and linked; another user's copy of a stored file is `duplicate`; every
  scan audit row says `skipped`. **Restore case:** an upload taken while the mover was
  stopped, its quarantine file removed and its row aged by 16 minutes (by hand, as the
  superuser of that throwaway database) → `rejected`, `upload_again`; the same file was then
  accepted again and loaded.
  The 2 failed checks were the script's own choice: it named a seeded contract that is
  already renewed as the renewal's target, so the confirmation answered `409` by the existing
  rule and the upload stayed waiting. Repeated by hand with a target that is not renewed:
  `204`, the upload `confirmed`, the old contract `renewed`. The question this raises is
  OPEN-33.
- **Dev stack:** `lease-rag-loader-1` was in a restart loop because the `db` and `api`
  containers had exited (both with code 255, at the same moment); the loader could not
  resolve `db`. Both containers were started again as they were (ports 55499 and 8011, no
  volume touched, 0037 not applied). Not a code fault; `db` and `api` have no restart policy.
- **CI on pull request #88:** the first run failed on two points, both fixed in the code:
  Semgrep refused six statements of `upload_repository.py` that were put together from
  constants (now each is one constant string), and two upload test modules read a synthetic
  PDF at import, before the session fixture had generated it on a fresh checkout (the PDFs
  are now generated at session start). The second run is green, the whole suite included
  (CI has Tesseract, so the test of F-143 runs there).
- **Not verified:** everything about the real clamd (see F-140); `scripts/dev/add-mover-role.sh`
  was not run (the end-to-end database was new and had the roles from its bootstrap); the
  load test (step 6).

### P-23 uploads: the CodeRabbit review of #88, OPEN-33 closed — 2026-12-28 (third session)

- **OPEN-33 closed** (Architect): no change to 0037 or the upload route; the screen does not
  offer a renewed contract as the target of a renewal; the confirmation's `409` stays the
  authority. Written into `frontend-api-needs.md`.
- **compose:** `restart: unless-stopped` on `db` and `api`, so a restart of Docker does not
  leave the stack half up (the cause of the loader's loop earlier today).
- **Review of #88: 13 threads, 12 fixed, 1 answered and recorded as F-144.** The fixes are
  listed in design section 11, last row but one. **0037 is touched by five of them:** the
  limits lock in `authz.submit_upload`; the contract row locks and the second access check in
  `authz.reject_upload` and `authz.accept_upload`; `is_current` in the lazy rejection of
  `ingest.store_upload`, with the column added to the definer's `SELECT` grant.
- Not fixed, F-144: Stage A2 reports every OCR error as `ocr_failed`. It is the behaviour of
  `main` and of the folder-sync path too; the Architect decides.
- A limit of the mover's rule "one file never stops the pass", seen while testing: a
  database error that hits every file (a missing privilege, here) counts as a failure of each
  file, and after three passes every waiting upload ends as `upload_again`. The pass report
  shows `failed` for all of them; nothing is lost but the users upload again.
