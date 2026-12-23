### User import and interim password login for go-live — 2026-12-23
- Branch `feat/user-import` from `main`. Decision by the project lead; rules answered by the
  Architect (OPEN-25, ADR-0015).
- Migration `0032_user_import.sql`: `authz.import_users(rows jsonb, reset boolean)` validates every
  row first, then creates or updates users (name, `administrator`/`city_reader`, cities; «الكل» =
  cities active now), sets argon2id temporary passwords for new users (or all with reset, ending
  their sessions), and writes one audit row with the importer and counts. New grant to
  `lease_authz_definer`: INSERT (external_subject, email, display_name) and UPDATE (display_name)
  on `app.users`, with an INSERT policy for the runtime group. Needs security review.
- CLI `python -m lease_rag.infrastructure.user_import import-users FILE.csv --as LOGIN
  (--password-file PATH [--reset-password] | --dry-run)`: CSV UTF-8 with BOM; errors by row
  number and reason only; password file new, mode 600, outside any git repository, removed when
  nothing was applied; no name, number or password in output or logs.
- Deactivation (item 4) already existed (`PATCH /admin/users/{id}` ends sessions in the same
  transaction); a test now covers it for an imported user.
- `Authenticator` interface already existed; ADR-0015 amends ADR-0012 decision 3 (conditional on
  the CEO's written risk acceptance: internal network only, same-day deactivation, lockout).
- `.gitignore`: `*.csv`, `*.xlsx`, `*.xls`, `imports/`.
- Tests: unit `test_user_import_sheet.py`; DB `test_user_import.py` (validation, all-or-nothing,
  idempotency, reset, audit counts, permission, self-demotion, CLI password file mode and refusal,
  no password or employee number in output or logs, dry run, deactivation).
- Review fix (Architect, Medium): a row whose existing user holds a reserved role (permission
  `contract:read_all` or `contract:ingest`: `reader_all`, `ingestion_service`) is refused with
  `rejected:reserved_role` and the whole import applies nothing; such users are never changed.
  DB tests for both roles.
- CodeRabbit (2026-12-23): a row the csv module refuses (for example a field over its default size limit, which is kept) is a row error `unreadable_row` with its row number; no employee is returned and nothing is applied. Unit test with an oversized field.
