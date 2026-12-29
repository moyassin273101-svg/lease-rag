### Uploads follow-ups (after #88): F-144, the blocked mover, the limits lock — 2026-12-29

- Branch `fix/uploads-followups` from `main` at 5bcb38e. No migration, no new dependency.
- **F-144 (decided by the Architect).** `run_a2` (`ingestion/steps.py`) no longer answers
  `ocr_failed`. `ocr_failure_reason` sorts a failed OCR call: `ocr_unavailable` for the
  environment with evidence (no binary, no language data, no memory, no disk, a killed
  process, a timeout) and `ocr_error` when the engine ended with an error of unknown cause.
  Both fall to `try_again_later` in `app.upload_reason` (its `ELSE`), so migration 0037 is
  unchanged. The loader tries `a2_ocr_unavailable` again (with its usual back-off and
  limit); `a2_ocr_error` waits for an administrator's reprocess. The folder sync uses the
  same step, so the same classes. A missing binary used to end the step's process
  (`a2_crashed`); it is now `ocr_unavailable`.
- A page with no readable text never was an OCR failure: Tesseract reads it and returns no
  text, and the loader refuses the document as `no_searchable_text` (`no_readable_text` for
  the uploader). A test now states this.
- **F-145 (Medium, new): a database error that hits every file.** `Mover.run_once` sorts
  errors by class (design 3.4, the table). Blocking classes stop the pass at the file that
  met them: nothing after it is touched, nothing is counted, nothing is rejected or removed,
  also after 24 hours. The pass line is a warning when the pass is blocked; the alarm is on
  the monitoring list of the deployment plan (no monitoring exists yet).
- **A consequence to know:** one file with a lasting database error of no known class, on a
  system with no other upload, now waits instead of being rejected after three passes. After
  30 minutes admission closes for everyone (`scan_backlog`) until an operator acts; the
  alarm is the way it is seen. This follows from "never count against a file without
  evidence".
- The same rule is applied to the quarantine folder (no permission, no room, no handles):
  `quarantine_error`. The lead's text names database errors; this extension is mine, for the
  same reason, and is one small set of error numbers (`_BLOCKING_ERRNOS`).
- **The limits lock** has its concurrency test (`tests/db/test_concurrency.py`): 29
  unfinished uploads, two sessions, the second waits for the lock and is refused.
- Not verified: Tesseract's real messages for missing language data were taken from its
  source texts, not from a run (no Tesseract on this machine; CI has it but no test removes
  its language data).

### Round of 2026-12-29: main merged, the upload scenarios in CI, the load test

- `main` merged in (#89, frontend and documents only).
- **The e2e job runs the upload scenarios** (`.github/workflows/ci.yml`, a commit of its own):
  scenarios 25 to 29 of `frontend/e2e/uploads.spec.ts` with `E2E_UPLOADS=1`, against the
  mover, the three sandboxes and the loader on the job's throwaway stack, the scan off. Four
  synthetic PDFs are generated on the runner, outside the checkout. The services start after
  the other specs (no other spec runs beside a loader) and before the password login.
  - Time: the job took 357 to 392 s without the scenarios and 510 s with them, so about 2 to
    2.5 minutes more (the scenarios themselves 71 s). The limit of the job is 25 minutes; it
    stays one job. No timeout inside a test was changed.
  - **Not steady yet:** the first run failed before any upload. The setup of the spec signs in
    twice; the second sign-in found no login button for 30 s, and the API received no request
    from that page. The same commit passed on the rerun. Cause not found. Changed after it:
    the services start in the step before Playwright and that step waits for the mover and the
    loader, and a failing run now prints the Vite log. The job is still not required (F-76).
- **Load test (step 6 of the design), on a separate stack** (`lease-rag-load`, own database
  and volumes, removed afterwards; images of `main`; one laptop with other work running;
  synthetic data only). The script lives outside the repository.
  - 1,000 generated contracts with 50,000 passages, plus the seed. 40 requests a row.
  - Contracts table, administrator (`GET /api/admin/contracts`), on warm connections: 50
    rows in any order p50 35 to 43 ms, p95 39 to 64 ms; 100 rows p50 65 to 74 ms, p95 78 to
    165 ms; filtered by status or city p95 30 to 43 ms and by text 57 to 61 ms in two runs
    (in a third, with other work on the machine, up to 265 ms). Readers' list (`GET /api/contracts`): p50 20 to 26 ms, p95 28
    to 41 ms, city user and read-all user. With 30 uploads waiting the same numbers.
  - On new connections the administrator's table has five slow runs of 0.7 to 1.0 s first:
    F-146 (HANDOFF section 6).
  - Chat tools, through `POST /api/chat` with the tool-calling fake model (the tool runs for
    real; no model time): list, count and aggregate, read-all user p50 92 to 138 ms, p95 123
    to 211 ms warm; city user p50 66 to 69 ms, p95 73 to 107 ms. Search was not measured here
    (F-108 has it).
  - Four bodies at once (two users, two each), 18 MB each, 20 uploads: all `202`, p50 300 ms,
    p95 350 ms; one at a time 121 ms. A fifth body while four are being read, and a third of
    one user: `429`, `upload_limit`, `Retry-After: 5`, in under 50 ms.
  - 30 uploads waiting (the mover stopped): each `POST` p50 46 ms, p95 64 ms, the last ten no
    slower than the first ten. Upload 31: `429`, `upload_limit`, `Retry-After: 60`, p95 34 ms.
    The administrator's upload list p95 36 ms, the uploader's own 21 ms.
  - After the mover started, all 30 (16 with a text layer, 14 scanned, one to a few pages)
    reached the administrator's list in 166 s, one after another: p50 82 s, p95 166 s from
    the mover's start, about 5.5 s a document. The 28 files of 18 MB took about 36 s each.
    None was lost, none rejected, no job failed.
  - Not measured: real contracts and their page counts, the real scan (off), the target
    host, search and chat with a real model during the backlog, the failure runs of the plan
    (a killed worker, a stopped embedder).
- **Review (CodeRabbit), two threads, both valid.** (1) A step name with a colon made the
  whole workflow file unparsable, so no job of `ci` ran on that push: my error, the name is
  reworded and the file is now parsed before a push. (2) The mover counted a database error of
  no known class against its file when another file had been stored, even if a later file
  then blocked the pass; with two earlier failures the file was rejected and removed in a
  blocked pass. Such an error is now not counted when the database or the quarantine blocked
  the pass (design 3.4), with a test.
