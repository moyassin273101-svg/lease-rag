### Page images for the confirmation screen: design only — 2026-12-24
- Branch `docs/page-images-design` from `main`. New `docs/design/page-images-plan.md`; new
  finding F-141 (High, go-live blocker) in HANDOFF.md §6; new OPEN-30 in
  `docs/security/database-security.md`.
- Facts were read from the code on `main` (`ingestion/steps.py`, `stage_a.py`, `sandbox.py`,
  `loader.py`, `compose.yaml`, migrations 0010, 0014, 0015, 0022). Nothing was measured: the
  sizes in the design are examples, and the design says so.
- Correction to the wording of the finding as first given: the API serves no page text either
  (`frontend-api-needs.md` §6 is not built, F-125); the terms endpoint gives value, page number
  and confidence.
- Nothing is built. Next: Architect approval and OPEN-30 (storage in PostgreSQL or files,
  resolution and format, gray or colour, no confirmation without images).
- 2026-12-24, later: the Architect approved the design and decided OPEN-30 (PostgreSQL under
  RLS, 150 dpi grayscale PNG pending the measurement, no confirmation without images);
  recorded in the design, in OPEN-30 and in the F-141 row.
- Measurement (§9 step 1) done on 40 synthetic contracts at 100, 150 and 200 dpi; the table
  and its limits are in the design, §2. At 150 dpi: scan about 150-170 KB per page, text layer
  about 50 KB; 80-90 ms per scanned page. Measured in the development container, not in the
  sandbox container; the script was a scratch file and is not in the repository.
