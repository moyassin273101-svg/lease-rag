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
