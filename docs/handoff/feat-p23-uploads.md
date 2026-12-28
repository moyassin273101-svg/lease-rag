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
- **Built:** table `app.uploads` (RLS, own rows only); 13 functions in `authz` and 4 in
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
