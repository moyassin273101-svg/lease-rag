### Page images (F-141, migration 0035) — 2026-12-24
- Branch `feat/page-images` from `main` after #73 (P-22) merged. Design:
  `docs/design/page-images-plan.md` with the OPEN-30 decisions; what was built is in its
  section 10 "As built".
- Stage A1 renders every page for viewing (`view-NNN.png`, 150 dpi, 8-bit grayscale; a page
  over 4000 pixels a side is rendered smaller). `A1Page.view` is required.
- The loader (`ingestion/view_image.py`, `ingestion/loader.py`) checks each file without
  decoding it (regular file with one name, at most 4 MB, signature, one bounded 8-bit
  grayscale `IHDR`, then only `IDAT` and one `IEND`) and stores it with the pages, in the
  transaction of the load. A page without an acceptable picture ends the job as
  `integrity_mismatch`; nothing is loaded.
- Migration `0035_page_images.sql`, additive: `app.page_images` (bytes in PostgreSQL, RLS
  `ENABLE` and `FORCE`, the read policy of `app.contract_pages`, job-scoped write for the
  loader without `SELECT` on the image column, an index per foreign key);
  `authz._has_page_images`, `authz.request_page_image_backfill`; `authz.confirm_contract` and
  `authz.confirm_contract_terms` of 0033 restated with one more refusal, `no_page_images`.
  No FORCE lift, no new permission.
- API: `GET /api/contracts/{id}/pages/{n}/image` (`contract:read`, one `404`, fixed
  `image/png`, `Cache-Control: private, no-store`, one `contract.read` audit row per served
  picture); `409` with `error.code` `no_page_images` on the confirmation routes;
  `POST /api/admin/page-images/backfill` (`contract:reprocess`). Documented in
  `docs/design/frontend-api-needs.md`, "Page images".
- Storage warning (Architect: 15 GB): the loader logs a warning, at most once an hour, while
  `app.page_images` takes more than `LEASE_INGEST_PAGE_IMAGE_ALERT_BYTES`. It is a log line
  only; nothing is notified.
- Development seed: every seeded page gets an empty gray placeholder picture, because the
  seeded documents have no PDF; otherwise no seeded contract could be confirmed.
- Choices made while building, for the Architect to see: (1) the backfill is a request through
  the API and an `authz` function, not an owner command with lifted `FORCE`; it queues
  `reprocess` jobs with reason `page_images`; (2) the placeholder pictures of the seed;
  (3) the middleware keeps `private, no-store` only for exactly that value; (4) the served
  picture is audited for every reader, not only for `contract:read_all` holders, as the design
  says; (5) a page larger than the bound is rendered smaller rather than refused.
- When this reaches a database that already has documents: no contract can be confirmed and
  no terms corrected until its current document has pictures. Run the backfill (an
  administrator, `POST /api/admin/page-images/backfill`, repeated until `missing` is 0); it
  needs the stored PDF of each document. The Stage A and loader images must be rebuilt
  together with the API: an old A1 writes no view files and every job then fails.
- Not built: the frontend panel (so F-141 stays open); a measurement of A1 with a 100-page
  scan in the sandbox container (the 300 s limit is unchanged); a notification for the
  storage warning.
