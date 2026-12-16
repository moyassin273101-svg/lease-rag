# 0010 — Right-sized scalability for v1

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Architect (design); project lead (user numbers, OPEN-22) |
| Related | OPEN-22, OPEN-7, OPEN-10, OPEN-12, ARCH-9, [ADR-0001](0001-single-organization.md), [ADR-0003](0003-hosted-models-with-conditions.md) |

## Context

The system is small and will stay small:

- about 1,000 contracts, about 9,000 pages, about 45,000 chunks; embeddings under 200 MB. Ten
  times that is still a few gigabytes.
- about **20 internal users** (OPEN-22, answered by the project lead on 2026-12-13). This ADR
  treats 20 as the worst case for users active at the same moment.
- The bottleneck is the latency and cost of the language model, not the volume of data.

Scalability components are often added by habit. Each one here is a place where contract data
could be copied outside the access checks, or where a revoked right could stay in effect. So for
each topic this ADR records the v1 decision, a **measurable** trigger for revisiting it, and the
security constraint that holds either way.

## Decision

### Initial v1 values (OPEN-22)

Set by configuration, not in code, and reviewed after the first month of real use.

| Setting | Initial value |
|---|---|
| API instances | 2 stateless instances, for availability; one instance alone carries the load |
| Chat requests | 10 per minute per user; at most 2 in-flight chat requests per user |
| Login | 5 failed attempts per account in 15 minutes, then a temporary lockout (audited) |
| Language-model budget | About 200,000 tokens per user per day as a starting cap. Planning estimate: about 5–6 million tokens per day in total (20 users × about 30 questions × about 9,000 tokens). No price is stated: cost depends on the provider chosen after OPEN-7 |
| OCR concurrency | CPU cores minus 2 on the ingestion host |

At this size, and at ten times this size, Redis, a CDN, read replicas, and sharding stay out of
version 1.

### 1. Load balancing

- **v1:** the API is stateless from the first day. Sessions are server-side, stored in
  PostgreSQL. At least 2 instances run behind an internal reverse proxy or load balancer that
  terminates TLS and runs health checks, once hosting is decided (OPEN-12). Timeouts are sized for
  streamed language-model responses. No sticky sessions.
- **Revisit when:** one instance can no longer carry peak load (measured CPU or response-time
  target missed with one instance out).
- **Security constraint:** no instance keeps authorization state that another instance does not
  see. Identity comes from the server-side session on every request (CLAUDE.md rule 5); the proxy
  never adds identity or scope headers that the API trusts.

### 2. Caching

- **v1:** **no shared cache** of contract content, retrieval results, citations, or
  language-model answers across users. API responses that carry contract data are sent with
  `Cache-Control: no-store`. In-process caching is allowed only for non-sensitive reference data
  (the city list, the permission catalogue) and for the short-lived per-user permission cache,
  which is invalidated on every change. No Redis in v1.
- **Revisit when:** a measured need exists (a named query or endpoint that misses its latency
  target because of repeated identical work).
- **Security constraint:** if a cache is ever added it is keyed by user, bound by a short
  time-to-live, and holds no contract text. A cache must never answer a request that the access
  checks would refuse now. Provider-side prompt caching is storage of contract text at the
  provider and falls under OPEN-7 and ADR-0003.

### 3. CDN

- **v1:** none. Static assets are served by the reverse proxy with hashed file names and a long
  cache lifetime. The API never passes through a CDN.
- **Revisit when:** measured static-asset load time for users in remote cities misses its target.
- **Security constraint:** data residency (OPEN-7). Only static, non-confidential assets could
  ever go to a CDN; no API response, no document, no page image.

### 4. Sharding

- **v1:** explicitly **not used**. It would break the single-database RLS model and vector search
  across contracts.
- **Revisit when:** a table passes tens of millions of rows, or a measured query misses its
  latency target after indexing. The next step would be PostgreSQL declarative partitioning (for
  example by city), not sharding.
- **Security constraint:** one database, one set of RLS policies. Any partitioning keeps RLS
  enabled and forced on every partition.

### 5. Replication

- **v1:** replication is for **durability**, not for scaling: point-in-time recovery with WAL
  archiving, and a standby for failover sized by the recovery targets (OPEN-10). No read replicas
  for scaling.
- **Revisit when:** the primary is measurably saturated by read load.
- **Security constraint:** replica lag delays revocations. Every read that an authorization
  decision depends on goes to the primary. Replicas and backups hold confidential data and get the
  same protection as the primary. Nothing here is claimed as in place until verified in the real
  environment (CLAUDE.md rule 14).

### 6. Message queue

- **v1:** the PostgreSQL job table with `FOR UPDATE SKIP LOCKED` (already decided, ARCH-9), plus:
  a lease (visibility timeout) on a claimed job; retries with exponential backoff; a maximum
  number of attempts, after which the job gets a dead-letter status that admins can see;
  idempotency by content hash; a concurrency cap per job type. No Kafka, RabbitMQ, or Redis queue.
- **Revisit when:** hundreds of jobs per second, or more than one consuming system.
- **Security constraint:** jobs stay inside PostgreSQL under RLS; a job carries identifiers, never
  contract text; a failed job is visible and never dropped silently.

### 7. Rate limiting (required in v1 — OWASP API Security Top 10, API4)

- **v1:**
  - per-user requests per minute on chat endpoints, and a cap on in-flight chat requests per user;
  - a per-user daily language-model token budget;
  - limits on login and authentication attempts;
  - a global cap on concurrent OCR jobs;
  - outbound: `Retry-After` and `429` from Microsoft Graph and from the language-model provider
    are honoured, with backoff.

  The limiter is application-level and keyed by the **authenticated user**. Its state is in
  PostgreSQL, so it is the same on every instance. A refused request gets `429` with
  `Retry-After`. Repeated limit hits are audited. The initial numbers are in the table above.
- **Revisit when:** the first month of real use shows the limits are too tight or too loose, or
  limiter queries become a measurable share of request time.
- **Security constraint:** a limit is never keyed by a client-supplied value; hitting a limit
  never reveals whether a contract exists; audit rows for limit hits carry IDs and counts only.

### Tests to add

These belong in `docs/security/database-security.md` §15. They are listed here, without
T-numbers, because the pull request that adds tests T24–T39 is still open; they take the next
free numbers once it is merged.

- No shared-cache path returns another user's contract data; responses with contract data carry
  `Cache-Control: no-store`.
- The rate limit returns `429` with `Retry-After` per user, and is consistent across two instances.
- Authorization-relevant reads never use a replica.

## Consequences

- Fewer moving parts: one database, one job table, no cache tier, no broker, no CDN. Less to
  secure, back up, and monitor.
- Each excluded component has a written trigger, so adding one later is a measured decision with
  a new ADR, not a habit.
- Rate limiting and the token budget are v1 work, not hardening: they protect cost and
  availability from the first day.
- The Phase 7 load test measures against the triggers in this ADR.
- Limiter state and sessions add small, write-heavy tables to PostgreSQL; they hold no contract
  data but are subject to the same migration and grant rules.
- Follow-up once the open documentation pull request is merged: add the three tests above to §15
  with T-numbers, add this ADR to the index in `docs/adr/README.md` and to `HANDOFF.md`, and add
  the load-test wording to the Phase 7 row of the build plan.

## Addendum

- 2026-12-14 (P-10, after the pull requests for ADR-0006 to ADR-0009 and for this ADR were
  merged). The body above is unchanged; these lines complete it.
  - **Tests.** The three tests under "Tests to add" are now numbered in
    [database-security.md §15](../security/database-security.md#15-security-testing): **T40** (no
    shared-cache path returns another user's contract data), **T41** (per-user rate limit, `429`
    with `Retry-After`, consistent across two instances), **T42** (authorization-relevant reads
    never use a replica).
  - **References.** Where the body speaks in words of the folder sync, Microsoft Graph, the
    fetcher and loader, or the ingestion job table, the decision is
    [ADR-0007](0007-folder-sync-microsoft-graph.md). Where it speaks of cities, city-based access,
    or partitioning by city, the decision is [ADR-0008](0008-city-based-access.md).
  - **New tables.** The two "small, write-heavy tables" named under Consequences are specified in
    [database-security.md §4](../security/database-security.md#4-database-roles-and-privileges),
    §5.1, §6, and §10:
    - *Sessions:* only a hash of the session token is stored; short absolute and idle expiry;
      expired rows are purged automatically; lookup only through an `authz` function by token
      hash, with no direct read by the runtime role; RLS and grants under the existing rules;
      never logged.
    - *Rate-limit state:* `user_id` plus counters and timestamps, no request content; kept for
      24 hours; privileges for `lease_app_rw` only; RLS limited to the user's own rows.
    - Tests **T43** (token stored hashed only), **T44** (expired sessions rejected and purged),
      **T45** (rate-limit rows contain no request content).
  - **Follow-up closed.** The index row in `docs/adr/README.md`, the Phase 7 row of the build
    plan, and `HANDOFF.md` now name this ADR.
- 2026-12-14 (P-13, decision F-52 by the Architect and the project lead). The body above is
  unchanged; these values complete the table "Initial v1 values":
  - **General API requests:** 120 per minute per user, fixed one-minute window, state in
    PostgreSQL (`rate_limit_state`). Until now this was a development assumption; it is now the
    v1 value.
  - **Chat requests:** 10 per minute per user and at most 2 in flight, confirmed; applies when
    chat exists (Phase 6).
  - **Login abuse limits** (built in P-13, tests T50): in addition to 5 failures per account in
    15 minutes, 20 failures per source address in 15 minutes (the socket address, or the
    `X-Forwarded-For` client only when the peer is a configured trusted proxy), and a global
    circuit: more than 50 failed logins in 5 minutes answers `429` to failing logins for the rest
    of that window and the next. Known users still log in while the circuit is open.
- 2026-12-15 (P-14 PR-C; Architect decision recorded in HANDOFF §4). **Search limit:** keyword
  search (`POST /api/search`) has its own per-user counter of 30 requests per minute
  (`LEASE_RATE_LIMIT_SEARCH_PER_MINUTE`), in the same table and fixed window as the general
  limit and counted after it; a refusal is `429` with `Retry-After` and an audit row with the
  reason `search_rate_limit`. A request refused for a missing permission is not counted.
