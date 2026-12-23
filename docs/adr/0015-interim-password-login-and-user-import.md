# 0015 — Interim password login for go-live, and the user import

| | |
|---|---|
| Status | Accepted, conditional (the CEO's written risk acceptance is pending) |
| Date | 2026-12-23 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | Amends [ADR-0012](0012-authentication.md) (decision 3 and the 2026-12-20 addendum), OPEN-14, OPEN-16, OPEN-25 |

## Context

[ADR-0012](0012-authentication.md) made Microsoft Entra ID a condition for real contracts, and its
2026-12-20 addendum limited the interim username and password login to synthetic data. On
2026-12-23 the project lead decided to keep the username and password login for go-live and to
add Entra ID later. Users are created from an employee sheet that stays on the project lead's
machine. The rules of the import were answered on 2026-12-23 (OPEN-25).

## Decision

1. **Interim password login is accepted for go-live, pending the CEO's written risk acceptance.**
   Until that acceptance is recorded, ADR-0012 decision 3 still applies. Conditions that must all
   hold while the password login is used with real data:
   - the application is reachable from the internal network only;
   - a leaver is deactivated on the same day (`PATCH /admin/users/{id}`, which ends every session
     in the same transaction);
   - the failed-login lockout stays on (the per-account and per-source counters of P-18).
2. **Authentication stays behind the `Authenticator` interface** (`services/auth.py`). Entra ID is
   added as another authenticator, without schema rework: users keep their row and their grants;
   only `users.external_subject` (today `pw:<employee number>` for imported users) is mapped to
   the Entra ID subject, and `app.user_credentials` is no longer used for that user. Authorization
   never depends on the authenticator.
3. **Users are created only by the user import** (`python -m lease_rag.infrastructure.user_import
   import-users`), run by the operator as a named administrator (`--as <login name>`) through
   `lease_app`; the database checks that person's `user:manage` and `user:manage_cities`
   (`authz.import_users`, migration 0032). No new database role.
   - The sheet is CSV in UTF-8 (Excel "CSV UTF-8"; a byte order mark is accepted). Columns:
     `employee_number` (the login name; 3 to 64 characters, shorter is refused, never padded),
     `name`, `cities` (Arabic names, or «الكل» for every city active at import time; later
     cities are not granted automatically), `role` (`admin` → `administrator`, `user` →
     `city_reader`). `contract:read_all` stays bootstrap-only (OPEN-16).
   - All rows are validated before anything is written; one bad row and nothing changes. The
     import is idempotent: an existing user is updated (name, role, cities) and gets a new
     password only with `--reset-password`.
   - New users get a random temporary password, hashed with argon2id in the application, that
     must be changed at the first login. The passwords are written only to a new local file the
     operator names (mode 600, never overwritten, outside any git repository); never to standard
     output, a log, the audit log, or the database in plain text.
   - A user who holds a reserved role (`reader_all`, `ingestion_service`: the permissions
     `contract:read_all` or `contract:ingest`) is never changed by the import; such a row is
     refused (`reserved_role`) and nothing is applied.
   - The audit log records the importing administrator and the counts, never a name, an employee
     number or a password.
   - Imported users get the e-mail placeholder `<employee number>@users.invalid`, which cannot
     receive mail.

## Consequences

- Go-live with real contracts no longer waits for Entra ID once the CEO's written risk
  acceptance is recorded; until then nothing changes. Entra ID remains the target.
- The employee sheet and the password file are personal data and secrets: both stay outside the
  repository (`.gitignore` lists `*.csv`, `*.xlsx`, `*.xls` and `imports/`).
- The import does not deactivate users missing from the sheet and does not reactivate inactive
  users: deactivation is a separate, explicit administrator action.
- Risk accepted with the conditions above: passwords are weaker than single sign-on with the
  company's identity provider (no central offboarding, no MFA).
