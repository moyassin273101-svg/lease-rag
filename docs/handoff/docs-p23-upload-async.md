### P-23 design update: asynchronous upload — 2026-12-24
- Branch `docs/p23-upload-async`, documents only. Nothing is built.
- `docs/design/p22-p24-plan.md`, P-23, new section "Upload is asynchronous": `POST /uploads`
  answers `202` after validation and enqueue (no parsing, scan or OCR in the request); one job
  per file in the existing `app.ingestion_jobs` (no second queue, ADR-0010); five states for
  the uploader derived from existing rows; retries and the dead letter as the uploader sees
  them; polling with backoff; a global OCR concurrency limit on the worker side and an
  admission cap (`429`); a load-test plan with 1,000 synthetic PDFs; twelve gaps against the
  worker code on `main`.
- The gap list was read from the code (`migrations/0011`, `0016`, `0019`, `0022`, `0023`,
  `ingestion/loader.py`, `ingestion/sandbox.py`, `compose.yaml`), not measured: no load test
  was run.
- Decided (Architect, 2026-12-24): gap 4 is accepted as oldest first, because the per-user
  limits are low; recorded in the gap table.
- Still for the Architect to decide: the value of the cap on unfinished jobs, and the list of
  reason codes shown to the uploader.
