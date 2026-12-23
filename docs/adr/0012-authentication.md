# 0012 — Authentication

| | |
|---|---|
| Status | Accepted; decision 3 amended by [ADR-0015](0015-interim-password-login-and-user-import.md) (conditional) |
| Date | 2026-12-14 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-14, OPEN-7, OPEN-15, [ADR-0010](0010-right-sized-scalability.md), [ADR-0011](0011-v1-technology-stack-and-repository-layout.md) |

## Context

OPEN-14 asked how users authenticate. The project lead answered on 2026-12-14: for the pilot,
OpenID Connect with external accounts (for example Google); later, Microsoft Entra ID. Phase 3a
needs a login to exercise authorization before any identity provider is connected.

## Decision

1. **Generic OpenID Connect behind one interface.** The application talks to an `Authenticator`
   interface. The identity provider is configuration (issuer, client, keys), not code: the pilot
   provider and Microsoft Entra ID are two configurations of the same OpenID Connect
   implementation. Authorization code never depends on which authenticator is in use.
2. **Only pre-provisioned users can log in.** An administrator creates the user first. A login
   succeeds only on an exact match of the verified e-mail address or the provider subject with
   that record, and only when the provider states `email_verified`. An unknown user, an inactive
   user, and an unverified address all get the **same** generic failure. Nobody is created by
   logging in.
3. **External personal accounts are allowed only while the system holds synthetic data.**
   Loading real contracts requires Microsoft Entra ID. This is a blocking condition for real
   data, next to OPEN-7.
4. **Sessions are the application's own** (ADR-0010): an opaque random token in an `HttpOnly`,
   `SameSite=Strict` cookie; the database stores only its SHA-256; short absolute and idle
   expiry. The identity provider's tokens are not the session and are not stored.
5. **Development login.** Until the OpenID Connect authenticator exists, a `DevAuthenticator`
   lets a developer choose a seeded user without a password. It is registered only when
   `LEASE_ENVIRONMENT=development` **and** `LEASE_DEV_AUTH=true`; with `LEASE_DEV_AUTH=true` in
   any other environment the application refuses to start.

## Consequences

- Phase 3a (prompt P-12) builds the interface, the sessions, and the development login. The
  OpenID Connect authenticator, and the administrator function that creates users, are a later
  prompt.
- `authz.resolve_login` stays the only mapping from an external identity to a user
  ([rbac-authorization.md §7](../security/rbac-authorization.md#7-api-authorization-flow)).
- First-login user creation, left open in earlier documents, is decided: there is none.
- Go-live with real contracts has one more gate: the Entra ID configuration, verified.
- OPEN-14 is decided (interim and target).

## Addendum — 2026-12-20: interim username and password login (P-18)

Decided by the project lead on 2026-12-20; design in
[p18-password-login-plan.md](../design/p18-password-login-plan.md).

- **Interim** username and password login replaces the development login for demos. Passwords
  are hashed with argon2id in the application; credentials are kept in their own table that only
  the `authz` functions reach. Decision 2 still holds: only pre-provisioned users log in (an
  administrator sets a temporary password for an existing user), and every refusal is the same
  generic failure.
- **Microsoft Entra ID remains required before real data** (decision 3 is unchanged). The
  password login is not a substitute for it and is used only while the system holds synthetic
  data.
- The development login (decision 5) stays development-only and is not offered when the password
  login is enabled (`LEASE_PASSWORD_LOGIN=true`).
