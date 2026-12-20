# P-18 — Username and password login (interim)

| | |
|---|---|
| Status | Plan, P-18 (project lead decision 2026-12-20) |
| Scope | Local development, synthetic data only. Interim: Microsoft Entra ID stays **required** before real data ([ADR-0012](../adr/0012-authentication.md), addendum) |
| Dependency | `argon2-cffi` (approved by name in P-18; MIT, verified below) |

## 1. Goal

Replace the development login for demos with a username and password, without weakening anything
ADR-0012 decided: only pre-provisioned users log in, one generic failure for every refusal, the
application's own sessions, and Entra ID before real contracts.

## 2. Decisions

1. **Credentials live in their own table**, `app.user_credentials` (migration 0030):
   `user_id` (PK, FK to `users`), `login_name` (unique, lower case, `^[a-z0-9_.-]{3,64}$`),
   `password_hash` (argon2id PHC string), `must_change` (boolean), `changed_at`.
   RLS `ENABLE` and `FORCE`; **no** privilege for the runtime roles: only the `authz` functions
   (owned by `lease_authz_definer`) read or write it. `users.external_subject` is unchanged, so an
   OpenID Connect user and a password for the same user can coexist and the password can later be
   removed without touching the user.
2. **Hashing in the application** with argon2id (`argon2-cffi`, RFC 9106 low-memory profile:
   t=3, m=64 MiB, p=4; parameters from the library's `PasswordHasher`). The database never sees a
   password. A hash with old parameters is re-hashed after a successful login.
3. **Login** `POST /api/auth/login {username, password}`:
   - the existing lockout (5 failures per subject and 20 per source in 15 minutes, the global
     circuit) runs first, keyed by HMAC of `password:<login name>` and of the source;
   - `authz.password_credentials(login_name)` returns user ID, hash and `must_change` for an
     active, non-service user, or nothing;
   - the password is verified against that hash, or against a fixed dummy hash when there is no
     user, so a missing user costs the same time as a wrong password (no enumeration by timing);
   - success: `authz.complete_password_login(user_id)` (audits `auth.login`), a **new** session
     (a session cookie sent with the login request is ended first: rotation), cookie as today
     (`HttpOnly`, `SameSite=Strict`, `Secure` outside development, path `/api`);
   - every refusal: `401` with the same body, and a failure recorded; `429` with `Retry-After` when
     locked. Wrong user, wrong password, inactive user and no password set are indistinguishable.
4. **Temporary passwords and first login.** An administrator sets a password; the server
   generates it (20 characters, `secrets`), returns it **once**, and stores it with
   `must_change = true`. A session whose user must change the password may only call
   `GET /api/me` (which says `must_change_password: true`), `POST /api/auth/password` and
   `POST /api/auth/logout`; every other route answers `403` (`password_change_required`).
5. **Setting a password:**
   - API `POST /api/admin/users/{user_id}/password` (permission `user:manage`; the target is
     found through the admin functions, so an unknown user is `404`; audited; the response is
     `{"login_name", "temporary_password"}`, `Cache-Control: no-store`). It also ends all of that
     user's sessions;
   - bootstrap tool `python -m lease_rag.infrastructure.bootstrap set-password --email ADDRESS
     --login-name NAME`, as `lease_bootstrap`, for the first administrator. It prints the temporary
     password once to the terminal and logs only the result code.
6. **Changing one's own password** `POST /api/auth/password {current_password, new_password}`:
   the current password is verified (same lockout); the new one has 12 to 128 characters, differs
   from the current one, and is not the login name; no composition rules (NIST SP 800-63B). On
   success all the user's sessions end and a new session cookie is issued. A breached-password
   check is left for later.
7. **Dev login** stays development-only. With `LEASE_PASSWORD_LOGIN=true` the dev routes are not
   mounted (and `/api/auth/dev-users` is `404`), so the frontend shows the password form.
8. **Never logged:** passwords, hashes, temporary passwords, login names (the logs carry result
   codes and request IDs only). The audit log stores the user ID, never the login name.

## 3. Database (migration 0030, additive)

- `app.user_credentials` as above; index on `lower(login_name)` (unique); FK index is the PK.
- Functions (`SECURITY DEFINER`, `lease_authz_definer`, `search_path` pinned, arguments checked):
  `password_credentials(login_name)`, `complete_password_login(user_id)`,
  `password_change_required(user_id)`, `set_password(actor-from-context, user_id, login_name,
  hash)` (needs `user:manage`; temporary), `change_own_password(hash)` (actor from context; clears
  `must_change`), `end_user_sessions(user_id)` (internal), `bootstrap_set_password(email,
  login_name, hash)` (for `lease_bootstrap` only).
- Grants: `EXECUTE` on the login functions to `lease_app_rw`; `bootstrap_set_password` only to
  `lease_bootstrap`. No table privilege for any login role.

## 4. Tests

- Unit: hashing and verification, policy (length, equal to current, equal to login name), dummy
  hash path, settings (`password_login` with `dev_auth`).
- Database and API (`tests/db/`):
  - login ok; wrong password, unknown user, inactive user, no password set → identical `401`
    body and headers (no user enumeration); timing of the unknown-user path runs a verification;
  - lockout after 5 failures per login name and per source; the circuit;
  - rotation: the cookie sent with the login is ended; logout ends the session;
  - must-change: every route but the three answers `403` until the password is changed;
  - change password: wrong current refused; all other sessions of the user end; new cookie;
  - cross-user: user A cannot set or change B's password (no `user:manage` → `403`; the
    self-change acts only on the session's user, never on an ID in the body); an admin can set B's;
  - the runtime role has no privilege on `app.user_credentials` (catalogue test);
  - nothing of a password, hash or login name reaches the application log.
- E2E: password login, forced change on first login, then the normal screens.

## 5. Frontend

The login screen asks `/api/auth/dev-users`: present → today's user picker; `404` → username and
password form. After a login with `must_change_password` the only screen is "change password".
An account menu entry "change password". Messages stay generic.

## 6. Dependency check

Checked from the installed package metadata (2026-12-20): `argon2-cffi` 25.1.0, `MIT`; its
dependencies `argon2-cffi-bindings` 26.2.0 (`MIT`; it bundles the reference Argon2 C code, CC0 or
Apache-2.0), `cffi` 2.1.1 (`MIT-0`) and `pycparser` 3.12 (`BSD-3-Clause`). The library's default
`PasswordHasher` is t=3, m=65,536 KiB, p=4, the second recommended profile of RFC 9106. Locked with hashes in
`requirements/runtime.txt` (and `ingest`, `dev` in order).

## 7. Not in P-18

OpenID Connect and Entra ID; self-service password reset by e-mail; a breached-password list;
creating users (they exist; the admin sets a password for an existing user); MFA.
