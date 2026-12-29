# fix/store-ownership

Session note, 2026-12-30. Order: Architect's message of 2026-12-30, item 1.

## What happened

The page-image backfill on the development stack queued 49 jobs; 40 ended `dead` /
`lease_expired` and no page image was made. The store volume's folder and its 40 PDFs belonged
to root (folder 0755, files 0600, written 2026-12-22). The loader and the mover run as uid
10001, so the loader could not read a file and the mover could not add one.

## Cause

The demo corpus (README, "Demo contracts with cities") was run in a plain `python:3.12-slim`
container with the compose volume mounted. That container runs as root and its image has no
`/store`, so Docker created the volume's folder as root, and the tool wrote private files as
root. The ingest image creates `/store` for uid 10001; a volume first mounted by a service of
that image belongs to 10001. The README did not name a user for this command.

## What was done on the development stack

`chown 10001:10001` on `/store` and its 40 `.pdf` files, in a one-off container of the ingest
image without a network. Nothing else was changed and nothing was deleted (approved by the
lead).

## What changed in the code

- `lease_rag/ingestion/store_check.py` (new): `check_store` and `require_store_user`.
- The loader checks at start that it can read the store and every stored file; the mover checks
  that it can add a file (a temporary file, removed at once). Each writes one line, for example
  `loader: the store can be read (40 files)` or `loader not started: the store cannot be read
  (unreadable_files: 40 of 40 files; process uid 10001, store owner uid 0)`, and ends with
  status 1 before a job or an upload is taken. The line holds no file name.
- `register`, the evaluation and the demo corpus refuse to write the store as root, or as a
  user other than the store's owner. A platform without user IDs (Windows) is not checked.
- README: the demo corpus runs as the store's owner (`--user 10001:10001`).

## Checks

- Unit tests: `tests/unit/test_store_check.py` (12 cases); all unit tests pass.
- ruff, format, mypy clean.
- The server is planned, not built or verified (deployment plan). As planned it runs the same
  images, so the loader and the mover make the same check there. The plan lists `seed`,
  `register` and `scripts/dev/` as absent; the modules of the demo corpus and the evaluation
  are inside the ingest image, where they run only with `LEASE_ENVIRONMENT=development` and,
  since this change, refuse to write the store as root or as another user than its owner.

## Open

- A stored file that turns unreadable while the loader runs still ends the pass with
  `loader error: PermissionError` and no error class for the job. The start check prevents the
  case that happened; the class is not added here.
