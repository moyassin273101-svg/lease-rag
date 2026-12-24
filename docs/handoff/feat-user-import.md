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
- CodeRabbit, second round (2026-12-23, 9 threads, all fixed):
  - `authz.import_users` checks `user:manage` and `user:manage_cities` again under the manager
    lock (as `authz.revoke_role`), and takes the lock of `authz.bootstrap_grant_read_all`
    (after the manager lock) so a grant of `reader_all` cannot land between the reserved-role
    check and the import's commit.
  - The importer's own row is refused (`self`) when it would change their own cities, as
    `authz.grant_city` / `authz.revoke_city`; their unchanged row is accepted.
  - A new user's address already held by another account: `rejected:email_taken` with the row,
    everything applied so far undone. Done by catching the unique violation around the apply
    step, because the definer role may not read `users.email` and no privilege was widened.
  - CLI: the password file is written (every byte, then `fsync`) inside the transaction, before
    the commit; if the write fails nothing is committed (exit 2). A refusal now keeps its audit
    row (only a dry run is rolled back). A failed close of the connection after the commit no
    longer hides the result. A refusal names the row of the file, also after blank lines.
  - Not covered by a test: the two races (re-check under the lock, bootstrap lock); they need
    two concurrent sessions held at a lock.

### Review round 3 (CodeRabbit, 7 threads) — 2026-12-24
- `authz._import_city`: a name that fits more than one city is refused (`unknown_city`), never
  resolved by `LIMIT 1`.
- `authz.import_users`: refuses `exceeds_actor` when the row's role holds a permission the
  importer does not hold (as `authz.grant_role`); never writes the importer's own cities (they
  can change under another administrator between the check and the apply step); keeps a grant
  of a city that is switched off (F-104), also in the importer's own-row check.
- The command: a settings error names the settings only, no value (`hide_input_in_errors`,
  exit 2); the password file is kept, with a message, when the passwords were written and the
  transaction then ended in an error (commit result unknown).
- The parser refuses a NUL character as `unreadable_row`.
- One test per fix (`tests/db/test_user_import.py`, `tests/unit/test_user_import_sheet.py`),
  including the interleaved one for the importer's cities.
