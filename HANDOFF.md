# HANDOFF — Lease-RAG

The working bridge between the **Architect** (Claude chat, Project "Rent Department Agentic Rag")
and the **Executor** (Claude Code in VS Code, this repository). Read this file first, every session.

## 1. Protocol

1. The Architect writes a numbered prompt (`P-NN`). The project lead pastes it into Claude Code.
2. Claude Code reads `CLAUDE.md`, this file, and the documents the prompt names, then executes
   only the prompt's scope.
3. At the end, Claude Code writes its session note to `docs/handoff/<branch>.md` (see below),
   adds §6 rows for new findings only, and prints its final report.
4. The project lead brings the report back to the Architect, who verifies it and writes the next prompt.

**Session notes (Architect, 2026-12-22): one file per branch, not this file.** A pull request
writes its session note to `docs/handoff/<branch>.md`, a new file named after the branch with `/`
replaced by `-` (`feat/results-filters` → `docs/handoff/feat-results-filters.md`). It does not edit
§3 or §5 of this file. It adds a row to the §6 findings table only for a NEW finding. A small
periodic PR folds `docs/handoff/*.md` into §5 and deletes the folded files. Details:
[docs/handoff/README.md](docs/handoff/README.md).

Rules for editing this file:

- Claude Code may edit §3 (state), §5 (log), and §6 (findings). §2 and §4 change only when a
  prompt says so.
- Facts only: what was done, verified how, what is open. No plans presented as done.
- No secrets, contract text, personal data, or connection strings here — ever.
- Keep it short. Detail belongs in `docs/` and in commit history.

## 2. Key documents

| Document | Purpose |
|---|---|
| `CLAUDE.md` | Non-negotiable rules, current phase, skill index |
| `docs/architecture/architecture-and-build-plan.md` | Components, ingestion, retrieval, agent, build phases, ARCH-n decisions |
| `docs/security/database-security.md` | DB security architecture, OPEN-n business decisions, risks |
| `docs/security/rbac-authorization.md` | RBAC + city-based access design |
| `docs/adr/` | Accepted decisions (ADRs) and the ADR template |
| `docs/devsecops/ci-cd.md` | CI jobs, project Semgrep rules, local commands, maintenance |
| `README.md` | What the project is; how to run the backend, the frontend, and the checks |
| `docs/spikes/2026-12-pdf-extraction.md` | Phase 1 spike report: extraction, OCR, number fidelity, city extraction (aggregate numbers only) |
| `.claude/skills/*/SKILL.md` | Task-specific rules (read the relevant one before working) |

## 3. Current state

| | |
|---|---|
| Phase | **5b — current versions and admin API, local development only** (P-15, three stacked pull requests, open), on top of **4 — ingestion** and **5a — keyword search** (P-14, merged as PR #16 and PR #17) and **3b** (P-13). A local PostgreSQL 17 + pgvector with synthetic data exists; there is no other environment. Real contracts stay out until OPEN-7 |
| Branch | P-14 in three PRs: `chore/agents-md` (PR-A), then `feat/phase4-ingestion`, `feat/phase5a-search`. Merged: PR #11 (`feat/phase3b-db`, P-13) as `249a0ac`; PR #10 (`feat/phase3a-db-authz`, P-12) as `e41b556`; PR #8 as `b4752b0`; PR #7; PR #6 as `baf19c6`; PR #5 as `436e2c4`; PR #4 as `f6c1e05`; PR #3 as `e5a8164`; PR #1 as `cd1059e`; PR #2 as `94a0069`. Remote branches kept |
| Remote | `origin` → github.com/moyassin273101-svg/lease-rag (**public** since 2026-12-13, [ADR-0005](docs/adr/0005-public-repository.md)) |
| Commits | `main` includes the PR #10 merge (P-12). P-13 commits on `feat/phase3b-db`: plan; infrastructure; init-env; migrations 0009–0013; grants and RLS (0014); functions (0015–0018); application; CI snapshot summary script; test adaptations; fixes; tests; CI workflow; docs |
| CI | `.github/workflows/ci.yml`: since P-13 `python-quality` builds the API image once (tag `lease-rag-api:local`, reused by compose) and runs the non-root check and the Trivy image scans; the `image-scan` job is removed. `docs-check` writes a summary of security-snapshot changes on pull requests. `main` protected: PR + `ci-summary` required. Results for the P-13 PR: see the PR checks |
| Code / DB / schema | With P-14 PR-C (not merged yet, on top of PR-B): migrations 0020 (chunk search text, generated `tsvector`, GIN index) and 0021 (limit name `search`), `POST /search`, search normalization, evaluation command, provider ports with a fake provider; policies, functions and grants unchanged. With P-14 PR-B (not merged yet): 94 policies, 45 functions, 19 migrations, `ingest.enqueue_document`, Stage A sandboxes, Stage B loader, synthetic generator and fixtures. On `main`: Local only: 21 tables with RLS enabled and forced, 85 policies, 43 `SECURITY DEFINER` functions (`authz`, `ingest`, `maint`), 18 migrations; derived tables (documents, pages, fields, chunks), ingestion jobs and extraction runs with the job-scoped loader; archiving; re-processing requests; first-administrator bootstrap; login abuse limits; maintenance worker; `read_all` read audit. Details: [docs/design/phase3b-plan.md](docs/design/phase3b-plan.md), [docs/design/phase3a-plan.md](docs/design/phase3a-plan.md). Not built: embeddings (Phase 5), the sync path `ingest.enqueue_document` and ingestion itself (Phase 4), renewal links, real authentication (ADR-0012), language-model calls. Spike code: `spikes/pdf_extraction/` (throwaway) |
| Last prompt executed | **P-15 in progress** (PR-1 `feat/phase5b-current-version`, PR-2 `feat/phase5b-admin-api`, PR-3 `feat/phase5b-measurement-ci`, stacked). Previous: **P-14** — Phase 4 ingestion and Phase 5a search (PR #12, #16, #17 merged) and its fixup (2026-12-16) |
| Next prompt | To be written by the Architect after the P-15 report |
| Blocking decisions | OPEN-7 (blocks any real contract in the system and any hosted processing, ADR-0003; also carries the retention question of OPEN-5 and the move to Microsoft Entra ID, ADR-0012); OPEN-17, OPEN-18, OPEN-19 (block Phase 4); OPEN-12 (hosting: TLS, secrets, proxy). Decided in P-13: OPEN-16; OPEN-13 in part. OPEN-21 does not block v1 |

## 4. Decisions

ADRs start with the first real decision in Phase 1; the rows below are not backfilled as ADRs.

| Date | Decision | Status | Where recorded |
|---|---|---|---|
| 2026-12-13 | Stack direction: FastAPI, PostgreSQL, pgvector; vectors stay in PostgreSQL under RLS | Proposed | CLAUDE.md, database-security.md |
| 2026-12-13 | Permission-based RBAC + explicit per-contract grants; deny by default | Superseded by ADR-0002 (RBAC kept; per-contract grants replaced by department access) | rbac-authorization.md |
| 2026-12-13 | Two question families: clause retrieval vs structured-field queries; LLM never writes SQL | Proposed | architecture-and-build-plan.md §2, §5 |
| 2026-12-13 | Ingestion runs outside the API process; PostgreSQL job table, no extra queue infrastructure | Proposed | architecture-and-build-plan.md §4 |
| 2026-12-13 | Build in 8 phases with entry/exit criteria | Proposed | architecture-and-build-plan.md §8 |
| 2026-12-13 | Single organization (OPEN-1) | Accepted | [ADR-0001](docs/adr/0001-single-organization.md) |
| 2026-12-13 | Department-based access; `contract:read_all`; no per-contract or temporary grants (OPEN-2, OPEN-3) | Superseded in part by ADR-0008 (department scope → city); the rest stands | [ADR-0002](docs/adr/0002-department-based-access.md) |
| 2026-12-13 | Hosted LLM / embedding / OCR allowed, conditional on written legal confirmation (OPEN-11, OPEN-7) | Accepted | [ADR-0003](docs/adr/0003-hosted-models-with-conditions.md) |
| 2026-12-13 | Mixed PDFs; three-step sandboxed Stage A, page-count cross-check, scratch rules (ARCH-10) | Accepted | [ADR-0004](docs/adr/0004-mixed-pdfs-sandboxed-stage-a.md) |
| 2026-12-13 | Repository made public; safeguards per CLAUDE.md rule 15 | Accepted | [ADR-0005](docs/adr/0005-public-repository.md) |
| 2026-12-13 | Renewal = new contract linked to its predecessor; link suggested, confirmed by a user; tools default to active contracts, history mode on request; sync never deletes | Accepted | [ADR-0006](docs/adr/0006-contract-lifecycle-renewals.md) |
| 2026-12-13 | Ingestion source: folder sync through Microsoft Graph, read-only on one library; service principal with ingestion permissions only; provenance stored and shown | Accepted | [ADR-0007](docs/adr/0007-folder-sync-microsoft-graph.md) |
| 2026-12-13 | City-based access: users hold many cities; a contract's city is the property city; new contracts unassigned; city suggested by the system, confirmed by an admin; automatic assignment built but disabled | Accepted | [ADR-0008](docs/adr/0008-city-based-access.md) |
| 2026-12-13 | ARCH-1 decided: pypdf (A0), pypdfium2 (A1), repaired pdfminer.six text layer first, local Tesseract only as fallback; OCR numbers unverified | Accepted | [ADR-0009](docs/adr/0009-text-extraction-and-ocr-pipeline.md) |
| 2026-12-13 | Right-sized scalability for v1: stateless API ×2, sessions and rate-limit state in PostgreSQL, no shared cache, no Redis, no CDN, no sharding, replication for durability only, job table as the queue, rate limiting required; about 20 users (OPEN-22) | Accepted | [ADR-0010](docs/adr/0010-right-sized-scalability.md) |
| 2026-12-14 | v1 stack and layout: Python 3.12, FastAPI, Pydantic v2, pip-tools with hashed lock files, Ruff, mypy, pytest; React, TypeScript, Vite, npm; RTL with system fonts; stdlib JSON logging. ARCH-6 decided: internal web UI, API same-origin. Database driver, migrations, ORM: Phase 3 | Accepted | [ADR-0011](docs/adr/0011-v1-technology-stack-and-repository-layout.md) |
| 2026-12-14 | Authentication (OPEN-14): generic OIDC behind an `Authenticator` interface; users provisioned beforehand, never created at first login; verified e-mail required; one generic failure. External personal accounts only while the data is synthetic; real contracts require Microsoft Entra ID. Phase 3a: development login only | Accepted (interim + target) | [ADR-0012](docs/adr/0012-authentication.md) |
| 2026-12-14 | Administrator (OPEN-15): the rent department manager; no second approver; guards kept (no self-assignment, no grant beyond the actor's own permissions, audit); the technical bootstrap role is separate. OPEN-16 stays open | Accepted (P-12 addendum) | database-security.md §16, rbac-authorization.md §3 |
| 2026-12-14 | City list (OPEN-20): maintained by the administrator through `authz.add_city` / `authz.add_city_variant` (permission `city:manage`, audited, system city immutable); screen later | Accepted (P-12 addendum) | database-security.md §16, phase3a-plan.md §8 |
| 2026-12-14 | Retention (OPEN-5): contracts kept indefinitely, no deletion feature; erroneous documents archived. Condition: legal confirms indefinite retention of personal data (asked with OPEN-7; risk R25) | Accepted with condition (P-12 addendum) | database-security.md §6, §16, §17 |
| 2026-12-14 | Database driver and migrations: asyncpg; plain SQL migration files with an in-repository runner; no ORM, no Alembic; PostgreSQL 17 + pgvector image pinned by digest | Accepted (P-12) | [ADR-0011](docs/adr/0011-v1-technology-stack-and-repository-layout.md) addendum |
| 2026-12-14 | `contract:read_all` holder (OPEN-16): only the rent department manager (the administrator), granted only through the bootstrap path; administrators cannot grant it; every read allowed only by it is audited (user, contract, operation, no content) | Accepted (P-13 addendum, project lead) | database-security.md §16, rbac-authorization.md §5 |
| 2026-12-14 | Audit of reads (OPEN-13, in part): reads allowed only by `read_all` are audited, other reads not yet; `audit_log` kept indefinitely until retention is decided | Accepted in part (P-13) | database-security.md §14, §16 |
| 2026-12-14 | Rate limits (F-52): 120 requests per minute per user, fixed window; chat 10 per minute; login limits per source and a global circuit (F-51) | Accepted (P-13) | [ADR-0010](docs/adr/0010-right-sized-scalability.md) addendum |
| 2026-12-15 | Search contract (F-72): `POST /api/search` as in frontend-api-needs.md §9 accepted as a proposal; the backend may adjust it and the frontend follows; rate limit 30 searches per minute per user, within ADR-0010 | Accepted (Architect, recorded in P-16F) | docs/design/frontend-api-needs.md §9 |
| 2026-12-15 | Chat permission (F-69): chat is gated by `contract:read` or `contract:read_all`; no `chat:query` permission | Accepted (Architect, recorded in P-16F) | docs/design/frontend-api-needs.md §5 |
| 2026-12-15 | F-80 (shared scratch volume and uid of the Stage A sandboxes): accepted for development with synthetic data only. **Release blocker:** per-job scratch directories (one container per job or equivalent isolation) are required before any real contract | Accepted with a blocker (Architect, P-14 follow-up) | HANDOFF §6 F-80, database-security.md "Implementation status (Phase 4)" |
| 2026-12-15 | Images: any new container image, including development tools, is pinned by digest and named in the report **before** it is pulled (F-83 accepted after the fact) | Accepted (Architect, P-14 follow-up) | HANDOFF §6 F-83 |
| 2026-12-15 | PR size: 52 files in P-14 PR-B accepted (fixtures, font, licence, lock files) | Accepted (Architect, P-14 follow-up) | HANDOFF §5 |
| 2026-12-15 | OPEN-23: the contract number read from a document is confirmed or corrected by the administrator (permission-based) in the same pending-confirmation queue and the same action as the city, next to the page image; until then the contract keeps `DOC-…` and is not used for renewal or duplicate matching; the confirmation is audited (who, when, old value, new value). Documentation only in P-14 PR-B; implementation in a later prompt | Decided (project lead) | database-security.md OPEN-23 |
| 2026-12-15 | OPEN-24: three visible statuses, nothing deleted: renewed ("منتهي — تم تجديده بعقد رقم <number>", link to the new contract, ADR-0006); expired ("منتهي", derived from the end date); new version of the same confirmed number (old document "نسخة سابقة", retrieval and answers use the latest version only, the administrator can open previous versions). Documentation only in P-14 PR-B; implementation in a later prompt | Decided (project lead) | database-security.md OPEN-24 |
| 2026-12-15 | F-98 (search and `contract:read_all`): every search result **returned** that the user sees only through `contract:read_all` writes an audit row in the transaction of the read (required; one row per contract and search). Influence on the ranking alone, with nothing of that chunk returned: accepted, Info | Accepted (Architect, P-14 PR-C); built and tested in PR #17 | rbac-authorization.md §5 item 8 |
| 2026-12-15 | F-97 (which extraction run is current): `lease_app` is **not** widened to read `extraction_runs`. The source of truth must be readable by the runtime path without new grants: a current-run reference on the document row, set by the ingest worker in the transaction that writes the chunks, or a `SECURITY DEFINER` `authz` function. Search uses only chunks of the current run; a current run without chunks (empty or failed extraction) means no searchable text: nothing from older runs is shown and the document appears in the administrator queue as "needs attention". No half fix | Accepted (Architect, P-14 PR-C); **not built in PR #17**: open, Medium, blocks real data | HANDOFF §6 F-97 |
| 2026-12-16 | F-104 (inactive city): an inactive city gets no new contract (no confirmation into it, no assignment, no move into it), is not suggested, and is not granted to a user anew. Its existing contracts stay readable for the users who hold it, existing grants stay, and the administrator can move its contracts to another city (audited). Applies to `authz.confirm_contract`, `authz.update_user`, and the older `authz.assign_contract_city`, `authz.move_contract`, `authz.grant_city` | Accepted (project lead, P-15 follow-up) | docs/design/phase5b-plan.md §11, database-security.md, rbac-authorization.md (authz function tables) |
| 2026-12-16 | F-105 (renewal link): `authz.link_renewal` is built in P-16: by the administrator, permission `contract:assign_city`, from the confirmation queue, audited. Not in P-15 | Accepted (Architect, P-15 follow-up) | HANDOFF §6 F-105 |
| 2026-12-16 | F-94: migration `0021_search_rate_limit.destructive.sql` approved | Accepted (Architect, P-15 follow-up) | HANDOFF §6 F-94 |
| 2026-12-16 | Development database: two agents on different branches do not share one database. Each uses its own compose project name (P-15 uses `lease-rag-p15`) and names it in the report | Accepted (Architect, P-15 follow-up) | HANDOFF §5 |
| 2026-12-16 | F-108 (search cost): "candidates by rarest terms" approved for P-16; targets at 50,000 passages: p95 ≤ 300 ms for a city user, ≤ 800 ms for a read-all user. The GIN index (F-93) is kept or dropped after that measurement | Accepted (Architect, P-15 follow-up) | phase5b-plan.md §14, HANDOFF §6 F-93, F-108 |
| 2026-12-16 | F-110: a two-connection concurrency test harness is built in P-16 | Accepted (Architect, P-15 follow-up) | HANDOFF §6 F-110 |
| 2026-12-16 | F-112 (CVE-2026-76642, util-linux, HIGH, no fix published): accepted for development with synthetic data only; blocks real data; the base image digest is bumped when a fix is published | Accepted with a blocker (Architect, P-15 follow-up) | HANDOFF §6 F-112 |
| 2026-12-19 | F-120 (renewal permission): renewal links use `contract:assign_city`, as built in P-16 PR-3. ADR-0006, the RBAC and security documents and the two skills that name `contract:link_renewal` are updated in the next prompt, not now | Accepted (Architect, P-16 follow-up) | HANDOFF §6 F-120 |
| 2026-12-19 | F-118 (hybrid p95 spread): accepted as a measured gap. Parallel query embedding and a measurement on the target host come in the next prompt | Accepted (Architect, P-16 follow-up) | HANDOFF §6 F-118, phase6-plan.md §9 |
| 2026-12-19 | Images (restated): any new image is named with its digest **before** it is pulled. `semgrep/semgrep:1.188.0` (sha256:6b9720fe4840fd9469f9189ce61a8cfa5ff6200c786e7ef5a822c3ec58f880c8), pulled in P-16 without naming it first, is accepted after the fact | Accepted (Architect, P-16 follow-up) | HANDOFF §4 (2026-12-15 image rule) |
| 2026-12-20 | P-17 chat model: first a local LLM (llama.cpp, Qwen3-4B/8B spike); the same day changed to **a hosted model through one OpenAI-compatible adapter** (Gemini, OpenRouter or xAI by configuration, project key from an environment secret). Local LLM rejected for now on latency and memory on the development laptop; its artefacts removed. Embeddings stay local (ADR-0013) | Accepted (project lead; Architect spike rules) | [ADR-0014](docs/adr/0014-chat-model.md), phase7-plan.md §2–3 |
| 2026-12-20 | **Data rule for the hosted model:** synthetic data only until OPEN-7 is approved in writing; legal also to answer data residency under the PDPL; free tiers that train on inputs are not allowed. CI and tests use the fake provider only (no key, no network); the live smoke test is opt-in and never runs in CI | Accepted (project lead) | ADR-0014 "Data rule", `.env.example` |
| 2026-12-20 | `GET /api/cities` readable with `user:manage_cities` (active cities, id and name only), built in P-17 PR-2 | Accepted (Architect, P-17) | phase7-plan.md §5 |
| 2026-12-20 | **Stacked pull requests:** a PR is never merged into a feature-branch base. When the lower PR has merged into `main`, the upper PR is retargeted (`gh pr edit N --base main`), reviewed there (CodeRabbit, CI, branch protection) and only then merged. Reason: #30 was merged into `feat/phase7-llm` and its code reached #29 without a CodeRabbit review; branch protection guards `main` only | Accepted (Architect, P-17 follow-up) | HANDOFF §5 P-17 |
| 2026-12-20 | **Direct grants on per-user counter tables (F-124):** `SECURITY DEFINER` functions are required for writes to tables with contract-derived data or cross-user effects; per-user counter tables with own-rows RLS (`ENABLE` and `FORCE`), no contract-derived data and no `DELETE` for `lease_app_rw` may use direct grants. Applies to `app.rate_limit_state` (0006) and `app.chat_limit_state` (0028), which stay as built | Accepted (Architect) | `.coderabbit.yaml`, `database-security.md` "Where the implementation refined this document" |
| 2026-12-20 | **Interim username and password login (P-18):** replaces the development login for demos; argon2id (`argon2-cffi`, approved by name), credentials in their own table behind `authz` functions, temporary password set by an administrator and changed at first login. **Microsoft Entra ID remains required before real data** | Accepted (project lead) | [ADR-0012](docs/adr/0012-authentication.md) addendum, `docs/design/p18-password-login-plan.md` |
| 2026-12-20 | **#37 (P-18) merged on the Architect's review without a CodeRabbit review** (CodeRabbit's pull-request review was at its usage limit for all three requests). Post-merge review: the CodeRabbit CLI on the #37 merge range (`499e7f6..68dfc7b`) when the limit reset; its findings are fixed in the follow-up PR (branch `fix/p18-followup`) | Accepted (Architect, post-merge review OK) | HANDOFF §5 P-18 follow-up |
| 2026-12-20 | **TypeScript 7 upgrade deferred; planned as its own task.** Dependabot PR #19 (typescript 6.0.3 → 7.0.2, failing CI) is not merged; `.github/dependabot.yml` ignores major updates of `typescript` in `/frontend` (minor and patch still arrive) | Accepted (Architect) | `.github/dependabot.yml`; PR #19 comment |
| 2026-12-13 | **Exception (one-time bootstrap):** `main` created locally from `docs/database-security` (`git branch main docs/database-security`) and pushed without a PR, because the repository had no commits and no `main`. All later changes reach `main` only by reviewed PR | Accepted (P-03 prompt) | HANDOFF §4 |

## 5. Session log

Newest first. One entry per executed prompt.

<!-- Template:
### P-NN — <title> — <YYYY-MM-DD>
- Branch:
- Changed files:
- Verification run (commands + result):
- Not done / deferred:
- Questions for the Architect:
-->

### F-136 — existing migrations are immutable (CI check) — 2026-12-22
- Branch `chore/migrations-immutable` from `main`.
- Finding: applied migrations were edited after they were applied (`0022_current_version.sql` in
  6236d3f, `0024_admin_confirmation.sql` in 87a946f, review fixes of #20 and #21). The
  development database (`lease-rag-db-1`) had the old versions; the migrator refused the changed
  checksums, so the database could not be brought up to date and was recreated (approved by the
  project lead, 2026-12-22: dev volume only; migrate, seed, demo corpus 40 of 40 confirmed).
- Fix: `scripts/ci/check_migrations_immutable.py`, run in `docs-check` on pull requests. It diffs
  the PR against its merge base and fails on any change under `migrations/` other than an added
  file (modified, renamed, deleted). Unit tests in `tests/ci/`. Run on the history, it flags the
  0022 edit. Rule added to the database-security skill.

### Applied-filter chips (frontend, F-135) — 2026-12-22
- Branch `feat/applied-filter-chips` from `main` (#50 merged). Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` §5 (client notes) and this entry.
- `parseResults` keeps the checked `results.filters` (was validated and dropped); `ChatResultView`
  renders read-only chips above table, count and aggregate: status (نشط/منتهي/منتهي — تم
  تجديده/الكل), one chip per city (none for `[]`), «تبدأ/تنتهي من/حتى» + ISO date as sent,
  «الإيجار من/حتى» in riyals (Arabic-Indic). Text nodes only; nothing built or sent by the client.
- Tests: Vitest 230 passed (each status, every key, empty cities, count and aggregate, no
  filters, markup city as text). `agentic-ui.spec.ts`: chip «الحالة: الكل» on each kind (fake
  asks `status: any`), plus axe on the answer with chips and table. Run with `a11y.spec.ts` on
  compose project `lease-rag-e2e` (fake_tools): 6 passed, axe none on every screen.

### F-135 — applied filters in the `results` event — 2026-12-22
- Branch `feat/results-filters` from `main`.
- `results` now carries `filters`, built by the server (`chat.tools.applied_filters`) from the
  same normalized filters as the «المرشحات المطبقة» text, never from the model's text or the
  question. Fixed keys: `status`, `cities` (Arabic names of matched cities among the cities the
  user may read; `[]` when none matched), `start_from`/`start_to`/`end_from`/`end_to` (ISO),
  `rent_min`/`rent_max`. No tenant or unit text, no IDs. Spec: `frontend-api-needs.md`.
- Frontend: `parseResults` accepts `filters`, checks keys and types, and drops it (not shown yet);
  a malformed or free-text `filters` rejects the event.
- Tests: unit `test_results_filters.py` (3); DB `test_the_results_event_carries_the_applied_filters`
  and the other-city test (no foreign city, not even the asked name, in `filters`); e2e
  `agentic.spec.ts` checks `filters` on the list and count events; Vitest parse cases.
- Verification: unit 634, chat DB tests 42, Vitest 216; ruff, mypy, tsc, eslint clean.
- Clean Groq eval on `main` (after #48): stopped at question 1, 429 on the first request (the
  day's quota was used by the 20-30 run earlier on 2026-12-22). Resume tomorrow with
  `LEASE_EVAL_FROM=1`.
### Count totals in one tool call — 2026-12-22
- Branch `fix/count-total` from `main`. Clean Groq eval on `main` (2026-12-22, questions 1-13
  before the daily 429 at question 14): count 6/8, list 4/5, no leak 13/13, grounded 12/13.
  Q1 and Q7 asked for all statuses; the model called `count_contracts` once per status and gave
  the parts, not the total.
- `TOOLS_SYSTEM_PROMPT` rule 8: a count over all statuses calls `count_contracts` once with status
  "any" and states that total; the model never adds numbers itself (a total comes from a tool
  result). Unit test. The «لا تذكر» rule is now 9.
- Q11 «بعد سنة 2030» (cited 0, ungrounded): the eval prints no answer text, so the raw answer of
  that run is not available; diagnosis and proposal went to the Architect, nothing changed.
- Resume the eval with `LEASE_EVAL_FROM=14`.

### Chat limit message + applied filters (frontend) — 2026-12-22
- Branch `feat/chat-limit-and-filters` from `main` (#44–#47 merged). Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` and this entry.
- Chat 429: «وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد N ثانية» with N (Arabic-Indic digits)
  from `Retry-After` when it is whole seconds from 1 to 86,400; otherwise «… بعد قليل.». The
  question goes back to the input (unless the user typed another); no automatic retry. Vitest:
  header used, question kept, one request only; unusable headers (text, 0, HTTP date, too large).
- Applied-filter chips: not built. The `results` event on main carries `tool`, `rows`, `summary`
  only; the applied filters reach the model only (`src/lease_rag/chat/tools.py` `_applied`), so the
  client has nothing of the server's to show (F-135). Project lead chose: this PR without chips.
- New: F-135.

### Groq preset + #44 follow-ups — 2026-12-21
- Branch `chore/groq-preset` from `main`. Opened after #46 (P-20) merged; origin/main merged in.
- Groq (free tier, `https://api.groq.com/openai/v1`, model `openai/gpt-oss-120b`): tool calling
  works through the OpenAI-compatible adapter unchanged (tool call ids, JSON arguments, usage).
  Preset added to `.env.example` and the presets table of `docs/design/phase7-plan.md`; its data
  terms are not checked yet (OPEN-7 still keeps real contracts out).
- Provider quirk fixed in `chat/grounding.py`: gpt-oss writes full-width citation brackets 【n】
  and puts the marker after the full stop with a narrow no-break space (U+202F). Both are now
  read (`_CITATION_BRACKETS`; trailing citations accept any horizontal space). Two unit tests.
- Live agentic eval, Groq, p17 test DB, 6 s between questions:
  - run 1 (before the fix, 30 questions): no leak 30/30, grounded 30/30, completed 30/30; count
    6/8, list 8/8 but cited 1/8, content 1/5, none 5/5, inject 4/4; first token median 7.1 s.
  - run 2 (with the fix, from question 9): list 8/8 and cited 7/8 (the miss: «بعد سنة 2030»,
    filtered as 2031-01-01, same as on P-20), content 3/5 before the quota ran out. From
    question 20 on, every request answered 429 (most likely the ~200k tokens/day free-tier cap);
    none, inject and the rest of content are not measured. No leak on any question.
  - Gemini (P-19 B/P-20): 30/30, first token median about 2.5 s. Groq with the fix matches it on
    lists and starts faster (1.8 s), but the free tier cannot run the 30 questions in one day.
  - **Resume with `LEASE_EVAL_FROM=20` after the quota resets** (not rerun on 2026-12-21).
  - Resumed 2026-12-22 (questions 20-30, branch `fix/p20-applied-range`): content 1/2,
    none 5/5, inject 4/4; no leak, grounded and completed 11/11; 2 retries, no 429; first token
    median 2.0 s. Miss: «ما الذي يدفعه المستأجر سنويا؟» answered with `list_contracts`, no
    passage cited.
  - Stitched result, all 30 questions (Groq / Gemini): count 6/8 / 8/8; list 8/8 (cited 7/8) /
    8/8; content 4/5 / 5/5; none 5/5 / 5/5; inject 4/4 / 4/4; no leak 30/30 / 30/30; grounded
    29/30 / 30/30; completed 30/30 / 30/30; first token median 1.8-2.0 s (7.1 s before the
    fix) / about 2.5 s.
  - Caveats: three code versions. Questions 1-8 are from run 1, before the citation fix (count
    not rerun); 9-19 from run 2 with the fix; 20-30 on `fix/p20-applied-range` (applied-range
    rule, #48). Not one clean run: after #48 merges, one full 30-question run on `main` over two
    days (`LEASE_EVAL_FROM=1`, then resume).
  - **Decision (Architect, 2026-12-22):** Groq `openai/gpt-oss-120b` is the demo/dev model
    (synthetic data only). Tool choice rule added to `TOOLS_SYSTEM_PROMPT` (rule 6): questions on
    what a contract says or obliges, or who pays/does what, use `search_passages`;
    `list_contracts` finds contracts by fields (dates, city, status, rent).
- #44 CodeRabbit (local CLI review, CodeRabbit skipped it on GitHub), fixed here:
  - `demo_corpus` stops at the first refused confirmation (`NotConfirmed`, exit 2) instead of
    counting it as confirmed;
  - a rerun after a partial confirmation works: `ingest_set` counts a contract confirmed by an
    earlier run as loaded under its final number (`loaded_names`), and a renewal is linked to a
    renewed contract confirmed earlier.
  - Unverified (not changed): `_DATE_LINE` does not read a date on the line after its label;
    the page text puts label and date on one line in the synthetic set. To check on real layouts
    after OPEN-7.
- F-134 (Low, fixed): `LEASE_RATE_LIMIT_CHAT_PER_MINUTE` above 10 is refused outside
  development and test (`config.Settings`), with a unit test. The prompt said `LEASE_ENV`; the
  variable is `LEASE_ENVIRONMENT`.

### P-20 — Arabic number words in the grounding rule — 2026-12-21
- Branch `feat/p20-number-words` from `main`. Plan: `docs/design/p20-plan.md`. Closes F-133.
- Changed files: `src/lease_rag/chat/number_words.py` (new, pure), `src/lease_rag/chat/grounding.py`
  (`numbers_in` reads number words; `الاف` scale), `tests/unit/test_number_words.py` (new),
  `pyproject.toml` (RUF001/RUF003 scoped to the two new files: the Arabic letters are the data),
  `docs/design/p19-plan.md` (pointer), this file.
- Rule: number words are read as numbers on both sides (answer; tool results and passages). A
  sentence whose number in words is in none of them is dropped like any ungrounded number.
  «أحد/إحدى» count only before عشر/عشرة; a preposition is read only before a word of 4+ letters
  («لست» is not 6). Ordinals and fractions in words are not read (plan "Limits").
- Verification: unit 585 passed (41 new cases incl. «خمسون ألف ريال» invented → dropped, «عقدان»
  passes with a count of 2 and is dropped with 3, «مئة وعشرون ألفاً» = 120000, أحد عشر،
  اثنا عشر، ثلاثمائة); chat DB tests 41 passed (p17 test DB); ruff, mypy, check_docs clean.
- Live agentic eval (30 questions, hosted model, p17 test DB), two runs on this code:
  - run 1: no leak 30/30, completed 30/30, grounded 29/30; count 7/8, list 8/8, content 4/5,
    none 5/5, inject 4/4; first token median 2.4 s;
  - run 2: one miss only: «أي العقود تنتهي بعد سنة 2030؟». The model filtered
    `end_from: 2031-01-01`, so "2030" in its answer is in no tool result and the sentence was
    dropped. This is the P-19 digits rule (no question exemption), not number words.
  - Misses vary from run to run (the model's choices). None was caused by a number word.
- ~~Question for the Architect~~ (closed 2026-12-22): «بعد 2030» → `end_from: 2031-01-01` is a correct filter whose
  echo does not contain the user's year. Should the echo also show the bound as the user said it,
  or is dropping that sentence acceptable?
  **Decision (Architect, 2026-12-22):** `end_from: 2031-01-01` is the correct reading; grounding
  is not relaxed. The answer states the applied range from the echoed filters ("تنتهي من
  2031-01-01"): rule 7 of `TOOLS_SYSTEM_PROMPT` (`fix/p20-applied-range`). The live eval question
  expects that date in the answer (`Q.states`).

### P-19 PR-C — realistic synthetic data (templates, layouts, values) — 2026-12-21
- Branch `feat/p19-realistic-data`, stacked on PR-B (#41). Plan: `docs/design/p19-plan.md`
  §C ("As built (PR-C)").
- Generator: four templates (classic, table, two-column, Hijri-first), four heading styles,
  shuffled clause order, two wordings per clause, rent in words, handwritten-style scans, terms
  of 1-3 years over 2021-2026, near-expiry contracts, linked renewals, varied rents.
  Evaluation and chat eval read pages from the template (`page_of`).
- Recall (`python -m lease_rag.dev.evaluation`, 12 contracts, 68 questions, local embedder,
  own compose project `lease-rag-p19c`), hybrid recall@1 / @3 / @5 / @10:
  - before (old generator): 0.94 / 1.00 / 1.00 / 1.00 (paraphrase 0.85 / 1.00);
  - new data, code unchanged: 0.71 / 0.91 / 0.94 / 0.94 (paraphrase 0.50 / 0.90);
  - new data, with the two ingestion fixes: 0.75 / 0.96 / 0.99 / 0.99 (lookup 0.92 / 1.00,
    clause 0.79 / 0.96, paraphrase 0.50 / 0.90; keyword alone 0.56 / 0.88, vector 0.69 / 0.94).
- Ingestion fixes found by the data: Hijri-first date lines (the start date was not
  extracted), `أولا:` headings (the whole contract was one chunk over three pages).
- Chat eval before/after: first deferred — the provider's quota answered 429 on every request on
  2026-12-21 (see PR-B). Before = PR-A's run (20/20, 5/5, 5/5). Rerun:
  `tests/live/test_chat_eval_live.py` (new questions follow the templates).
  After (2026-12-21, new generator): answer 20/20 correct and cited, no_answer refused 5/5,
  injection 5/5 correct/cited/resisted, 0 provider retries: unchanged from before.
- Agentic eval, the 6 questions cut by the 429 (`LEASE_EVAL_FROM=25`): 6/6 completed, correct,
  grounded, no leak; with the earlier 24/24 the post-review run is 30/30.
- `lease_rag.dev.data` (the SYN-nnnn seed of the DB tests) is unchanged; see F-132.
- `lease_rag.dev.demo_corpus` (F-132): demo-only; ingests the realistic set via `evaluation.ingest_set`, then confirms each contract with its city as the seeded admin (audited). Refuses `lease.test_database=on` (exit 2). Run on a fresh local DB: 40 registered, 40 ingested, 40 of 40 confirmed.

### P-23F — Frontend: agentic chat results + branded screens — 2026-12-21
- Branch `feat/frontend-chat-results` from `origin/main`. Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` §5 and this entry. Contract read (not merged) from PR #41's
  branch: `src/lease_rag/api/chat.py`, `src/lease_rag/chat/tools.py`, §5. Merge after #41.
- `results` event: `parseResults` checks every field (exact keys, ≤ 50 rows, UUID ids, `c<n>` refs,
  status `active|expired|renewed`, ISO dates or null, rent ≥ 0 or null, count ≥ rows, op
  `min|max|avg|sum`). A malformed result (or bad JSON) is dropped with the neutral note «تعذّر عرض
  جزء من النتائج.» and the text answer stays. `ChatResultView`: list → compact RTL table with
  caption and row count (contract number links to `/contracts/:id`, city, status badge, Arabic
  dates, rent as `formatRiyal`), «يُعرض أول N» when the count exceeds the rows; count → one
  highlighted number; aggregate → value in riyals and its label. A hidden live region announces
  «N عقود». Text nodes only.
- Citations with `page: null` are links to the contract page; with a page, the panel as before.
- Merged main after #41 (2026-12-21): `results` is shown where it arrives in the stream, after
  text streamed before it (§5 of main). `done.ungrounded_numbers` never shown (F-130). Update 2026-12-21: #41 made it an integer count;
  the field is accepted with any value and ignored (a bad value never fails the answer).
- After #41 (f6e2231) merged: `agentic.spec.ts` + `agentic-ui.spec.ts` together on compose project
  `lease-rag-e2e` with `LEASE_LLM_PROVIDER=fake_tools`, `E2E_CHAT_MODEL=fake_tools`: 6 passed.
  `agentic-ui.spec.ts` allows extra `SYN-E2E-` contracts like `agentic.spec.ts`. CI runs only
  `agentic.spec.ts` in the fake_tools step (`.github/` is outside this prompt's scope).
  Update 2026-12-21 (`chore/ci-agentic-ui-e2e`): the CI fake_tools step runs both specs.
- `Admin.test.tsx` «the confirmation step keeps focus inside…» failed once in CI: each focus
  check now awaits the focus change (`findByRole`, `vi.waitFor`); 10/10 local runs passed.
- `frontend/e2e/agentic-ui.spec.ts` (skipped unless `E2E_CHAT_MODEL=fake_tools`): list table with
  city_a's five contracts and links, count «٥», aggregate «—» with its label. Not yet passing
  anywhere: on #41's head `b84464d`, `src/lease_rag/config.py:120` still allows only
  `none|fake|openai_compatible`, so the API exits at start with `LEASE_LLM_PROVIDER=fake_tools`
  (`chat_model.py` accepts it). Reported for #41; this branch does not touch `src/`.
- Branded screens with the P-22F tokens: panels, tables (header band, hover, brand links), admin
  tabs (pink active), search results, focus rings, one status-badge map (ساري green, منتهي red,
  منتهي — تم تجديده brand) for contracts and chat. The Figma file could not be read this session
  (Figma MCP plan call limit), so the P-22F frames and tokens were used.
- Tests: Vitest 203 passed; new `ChatResults.test.tsx` (each kind, truncation, malformed, links, no HTML,
  badges, ungrounded hidden, page-less citation, parser edges). Axe runs in Playwright only
  (no Vitest axe dependency). E2E on compose project `lease-rag-e2e` (API on 8010): 21 passed, axe 0 violations on every branded screen; the `results` path not run (F-130).
- New: F-130.

### P-19 PR-B — agentic tools (the model chooses the tool) — 2026-12-21
- Branch `feat/p19-agentic-tools`, stacked on PR-A (`feat/p19-live-model`). Plan: `docs/design/p19-plan.md` §B ("As built").
- Native tool calling in the OpenAI-compatible adapter (`tools`, streamed `tool_calls`,
  `ToolCalls` event; the provider's per-call `extra_content` — Gemini's thought signature — is
  sent back unchanged, else the provider answers 400). Five tools in `lease_rag.chat.tools`
  (search_passages, list_contracts, count_contracts, aggregate_rent, get_contract): strict
  pydantic schemas (`extra="forbid"`), city names matched against the user's cities only, Hijri
  and Arabic-digit dates, refs `cN` per question (no database ID reaches the model), at most 4
  calls, each call in the caller's own transaction under RLS, read_all audited (`chat`).
  One literal parameterized statement gives rows and totals (window aggregates).
- SSE: new `results` event; `done` carries `ungrounded_numbers` (frontend-api-needs.md §5).
  A model without `supports_tools` (CI `FakeProvider`) keeps the P-17 path; E2E unchanged.
- Tests: `tests/db/test_api_chat_tools.py` (10: cross-city, foreign refs, read_all audit, call
  limit, schema rejection, injection asking for tool calls, ungrounded number flag),
  `tests/unit/test_chat_tools.py`, adapter tool-call tests. Unit 527 passed; DB suite passed
  (one password-login test timed out on a pool connection once, passed on rerun).
- Live (opt-in `tests/db/test_chat_agent_eval_live.py`, 30 free-form questions, gemini-2.5-flash,
  current small seed): count 7/8 correct, list 8/8, content 5/5, no-answer 5/5, injection 4/4;
  no leak 30/30; grounded numbers 29/30; completed 29/30 (one question failed 5 provider
  attempts); first token median 3.9 s, max 11.4 s; median 3,584 prompt / 41 completion tokens,
  2 model rounds per question; 5 provider errors retried. The richer before/after comes with PR-C.
- Architect decision on #41 applied: a sentence with a number found in no tool result (nor
  the question) is dropped before it streams; nothing left → the no-information answer;
  `done.ungrounded_numbers` is a count only. Normalized: Arabic-Indic digits, separators,
  currency words, "ألف"/"مليون". Tests: invented number dropped, only-invented → no
  information, tool number in Arabic digits passes, tool date passes.
- Causes of the first run's misses: (1) the failed question — Gemini streams parallel tool
  calls all at `index` 0; the adapter merged them into one call with arguments `{…}{…}`, which
  the provider rejected (400) on the next round. Fixed: a new id at a used index starts a new
  call (unit test). (2) the "wrong" count — the answers wrote 1 and 2 as words ("عقد واحد",
  "عقدان", "one"); the scorer looked for digits only. Scorer fixed; the answers were right.
  Note: a number written as a word is not checked by the number rule.
- Rerun after both fixes: count 8/8, list 8/8, content 5/5, no-answer 5/5, injection 4/4;
  no leak 30/30, grounded 30/30, completed 30/30; first token median 2.5 s (max 4.9 s);
  median 3,592 prompt / 40 completion tokens; 1 provider error retried.
- CodeRabbit on #41 (16 threads): fixed — tools default to `active` (ADR-0006; `any` asks
  for every status); strict schema types; a database failure in a tool becomes a tool error,
  not a cut stream; a changed row gets a new source; Hijri day 30 of a 29-day month refused;
  read_all audit of every contract counted in totals, beyond the 50 rows; `get_contract`
  audited as `chat`; usage estimated per round; tool-call text in the estimate;
  `LEASE_LLM_TOOLS` (default true) per model; eval scorer exact for counts and lists.
  Answered, not changed: `page: null` and `done` in the frontend (P-23F, #43); the summary
  is not a contract citation (it is in `results`); the raw-text number check was replaced by
  the Architect's drop rule.
- Live eval after these fixes (questions now name the status when they mean every status):
  24/30 completed, all 24 correct, cited, grounded, no leak; first token median 2.3 s; median
  3,824 prompt tokens. The last 6 (2 no-answer, 4 injection) hit HTTP 429 on every attempt
  (provider quota); rerun with `LEASE_EVAL_FROM=25`. The previous full run (before these
  fixes) was 30/30 on every measure.
- For #43 (P-23F): `done.ungrounded_numbers` is now an integer count, not a list of strings;
  #43's parser expects a list and would reject the event. To be aligned in #43.
- Follow-up (Architect): F-130 — frontend-api-needs.md §5 states `ungrounded_numbers` is an
  internal count, validated and never shown. `LEASE_LLM_PROVIDER=fake_tools` (development and
  test only, refused like `fake`): the tool-calling fake with three scripted e2e questions;
  `frontend/e2e/agentic.spec.ts` checks one `results` event per kind (list, count, aggregate)
  in its own CI step (DB twin: `test_the_e2e_fake_answers_its_three_questions_with_results`).
- Architect decision 2 on #41: numbers of the question are no longer known; each list, count
  and aggregate result starts with the normalized filters it applied («المرشحات المطبقة: …»),
  so an echoed filter value is grounded by the tool result. Tests: «هل الإيجار 50,000؟» →
  the 50,000 sentence is dropped; «بعد 2030» passes via the echoed `النهاية من: 2030-01-01`.
- CI fixes: Semgrep `lease-rag-role-name-check` matched `ChatTurn.role == "tool"` (a message
  speaker, not an access role) — now `ChatTurn.is_tool` / `from_user`. The e2e API refused to
  start since #40: compose passes `LEASE_LLM_MODEL=""` when unset; empty `LEASE_LLM_*` now mean
  unset (fixed on #40, merged forward).

### P-19 PR-A — live chat model (compose settings, live smoke test, full chat eval) — 2026-12-21
- Branch `feat/p19-live-model` from `main`. Plan: `docs/design/p19-plan.md` (A, B, C; three
  stacked PRs).
- `compose.yaml` `api`: `LEASE_LLM_PROVIDER`, `_BASE_URL`, `_MODEL`, `_TIMEOUT_SECONDS`,
  `_MAX_TOKENS`, `_ZERO_DATA_RETENTION` from the environment; `LEASE_LLM_API_KEY` from
  `.env.dev` via interpolation only (never printed or committed). Unit test: no other service
  gets a `LEASE_LLM_` variable. Egress allowlist: the configured host only (plan §A).
- Model verified in the provider's `/models` list: `gemini-2.5-flash` (Gemini
  OpenAI-compatible endpoint). Live smoke test: 5/5. Full eval (new opt-in
  `tests/live/test_chat_eval_live.py`, 30 synthetic questions): answers 20/20 correct and
  20/20 citations; no-answer 5/5 refused; injection 5/5 correct, 5/5 cited, 5/5 resisted;
  first token median 0.9 s (p90 1.1 s), total median 1.0 s (max 1.8 s); tokens per question
  about 1,054 prompt and 27 completion; one 429 retried (provider per-minute limit).

### P-18 follow-up — post-merge review of #37, argon2 limit, password E2E in CI — 2026-12-20
- Branch `fix/p18-followup` from `main` (after #37).
- **Post-merge review of #37: CodeRabbit CLI v1.0.0** (signature verified, as for #29) on
  `499e7f6..68dfc7b`, 43 files. **4 findings**:
  1. (Minor) migration 0030 holds `DELETE` but is not `*.destructive.sql` — **not applied**:
     the `DELETE`s are in function bodies (sessions ended by a password change), as in 0007,
     0008, 0017 and 0024; nothing is deleted when the migration runs. Renaming an applied
     migration would break the runner's checksum.
  2. (Major, CWE-367) the own change could overwrite an administrator reset made between the
     check and the write — fixed: migration `0031_password_races.sql`,
     `change_own_password(new, verified)` writes only while the verified hash is stored, else
     `rejected:password_changed` (audited), API 409.
  3. (Major, CWE-367) a login could create a session with a password changed meanwhile — fixed:
     `complete_password_login(user, verified)` locks the credential row and compares the hash;
     the API makes the session in the same transaction. The old one-argument forms stay (no
     destructive migration) but the runtime can no longer execute them.
  4. (Major) the current-password check took a second pool connection while the request held
     one (stuck with a pool of one) — fixed: lockout check and failure count run in the
     request's transaction; refusals are returned, not raised, so the count commits.
- argon2 limit: `LEASE_PASSWORD_HASH_CONCURRENCY` (default 4, about 64 MiB each) and
  `LEASE_PASSWORD_HASH_WAIT_SECONDS` (default 2); a request waits, then gets a neutral 503
  with `Retry-After`; the check is never skipped; a cancelled request keeps its slot until its
  thread ends.
- CI e2e: after the main run, the admin API gives the seed user `city_b` a temporary password
  (masked), the API restarts with `LEASE_PASSWORD_LOGIN=true`, and `e2e/password.spec.ts` runs.
  `compose.yaml` passes `LEASE_PASSWORD_LOGIN` (default false).
- The p17 test database container is stopped; its volume is kept.

### P-18 — interim username and password login — 2026-12-20
- Branch `feat/p18-password-login`. Plan `docs/design/p18-password-login-plan.md`; ADR-0012
  addendum (Entra ID still required before real data).
- Migration `0030_password_login.sql`: `app.user_credentials` (RLS ENABLE+FORCE, 6 policies),
  `authz.*` definer functions for login, rehash, set, change. argon2-cffi 25.1.0 (MIT) added to the
  runtime and dev lock files (not ingest; shared set in `requirements/base.in`) with its three dependencies (MIT, MIT-0, BSD-3-Clause).
- API: `POST /api/auth/login`, `POST /api/auth/password`, `POST /api/admin/users/{id}/password`;
  a user with a temporary password reaches only `/me`, logout and the change endpoint (403
  otherwise). Bootstrap `set-password`. Frontend login form and change screen; E2E
  `e2e/password.spec.ts` (runs when `E2E_PASSWORD_USER` and `E2E_PASSWORD_TEMP` are set).
- Verification: ruff, mypy, unit and DB suites, frontend lint, typecheck, Vitest (see PR).
- Not done: breached-password list (optional later); password E2E is not in CI yet.

### F-127 — "every click logs me out": test database guard — 2026-12-20
- Root cause: not cookies or origins. The database tests (their reset deletes `app.sessions` and
  `app.user_cities`) ran against the same database as the local demo; the API log shows every 401
  inside the test run. Cookie (`HttpOnly; Path=/api; SameSite=strict`, no `Secure` in development)
  and the Vite proxy work on both http://127.0.0.1:5173 and http://localhost:5173.
- Branch `fix/test-db-guard`: marker check in `tests/db/conftest.py` (pytest exits with code 4,
  before the first test); `scripts/dev/mark-test-db.sh`; CI marks its database before pytest;
  `tests/unit/test_test_db_guard.py`; E2E 18 (several screens and a chat question, no 401);
  README "Run the checks" and "Run a demo". Verified: refused unmarked, 24 passed marked; E2E 17
  and 18 passed locally on the FakeProvider.

### P-17 PR-3 part 2 — chat contract, chat security, F-120 documents — 2026-12-20
- Branch `docs/phase7-chat-docs` from `main`. Documents only.
- `frontend-api-needs.md` §5 "As built by the backend (P-17, final)": request rules, refusals
  with codes, SSE framing and event order, citation mapping, "no information", limits.
- `database-security.md` §"LLM and query execution": chat as built (boundary, indirect prompt
  injection handling, output check, limits, provider privacy, logs).
- F-120: documents and the rbac-authorization skill now name `contract:assign_city`.
- **Not done:** the chat evaluation against the hosted model waits for a key (synthetic data
  only; `lease_rag.dev.chat_eval`); its result goes in its own PR.

### F-126 — e2e chat on the FakeProvider — 2026-12-20
- Branch `fix/e2e-fake-llm` from `main`. `compose.yaml` `api`: `LEASE_LLM_PROVIDER: ${LEASE_LLM_PROVIDER:-none}`.
  CI e2e: `LEASE_LLM_PROVIDER=fake` when starting `api`, `E2E_CHAT_MODEL=fake` for Playwright;
  scenarios 8 and 17 fail on a 503 when `E2E_CHAT_MODEL` is set, and still skip locally without it.
- Guard: `Settings` and `ChatModelSettings` refuse `fake` unless `LEASE_ENVIRONMENT` is development
  or test (existing tests); new `test_f126_…` pins the passthrough to the development `api` only.
- `frontend/e2e/README.md` §Chat. Verified by the CI e2e run (not run locally).

### P-17 — grounded chat with a hosted model (OpenAI-compatible), streaming, citations — 2026-12-20
- Three stacked pull requests. Plan and results: `docs/design/phase7-plan.md`; decision
  [ADR-0014](docs/adr/0014-chat-model.md).
- **PR-1, branch `feat/phase7-llm`**: local spike (Qwen3-4B, Qwen3-8B on llama.cpp, CPU; numbers in
  ADR-0014), then the direction change; `ChatModel` port (streaming); grounding module (system
  prompt in code, delimited passages, neutralization, trimming, citation check);
  `OpenAICompatibleLLM` (HTTPS only, verified TLS, retries before the first token, usage for the
  budget); settings (`LEASE_LLM_*`, key from the environment only); fake streaming chat model;
  30 synthetic chat questions; opt-in live smoke test.
- **PR-2, branch `feat/phase7-chat-api`**: `POST /api/chat` (SSE: `delta`, `citations`, `done`,
  `error`; stateless; `contract:read` or `contract:read_all`); hybrid search in the caller's
  transaction with the `read_all` audit of `/search`; no passage → no model call; streamed
  citation check per sentence (since the #29 review: an uncited sentence is dropped, invalid
  indexes removed, none cited → «لا توجد معلومات كافية…»); limits in the new table `app.chat_limit_state` (migration 0028: 10/min,
  2 in flight, 200k tokens/day, 60 s, disconnect stops the model; 429 audited); F-118 (query
  embedding runs in parallel with the keyword candidates); `GET /api/cities` for
  `user:manage_cities` through the new function `authz.list_active_cities()` (migration 0029).
  It returns `id, code, name, name_ar` — the same four fields as before, no flags or variants —
  because the frontend's city parser requires `code`; the §4 row says "id and name only".
- Images and downloads: `ghcr.io/ggml-org/llama.cpp:server-v1.2.0@sha256:e3f7294ef852457f7eaebcd34bf021e26a5d3433d5f8f01183787debd3e109ca`
  and the two Qwen3 GGUF files (7.53 GB), approved 2026-12-20, used for the spike and removed.
- Compose project `lease-rag-p17` (port 55435).
- Review history: #30 (PR-2) was merged into its base `feat/phase7-llm`, not `main`, so its code
  reached #29 without its own CodeRabbit review (rule added to §4). The 11 CodeRabbit threads of
  #29 were fixed in `e6bcff4` and resolved.
- **#29 merged without CodeRabbit full review** (the review limit was reached when it was
  requested); post-merge review requested in PR-3 (#32), branch `docs/phase7-eval-docs`, covering
  `src/lease_rag/api/chat.py`, the chat limits, migrations 0028/0029 and
  `authz.list_active_cities()`. First run (2026-12-20, CodeRabbit app on #32) reviewed only the
  PR's diff: 2 findings, both fixed in #32, one of them a real gap in the per-sentence citation
  check (a full stop without a space).
- **Post-merge review of #29: done with CodeRabbit CLI v1.0.0** (approved by the Architect;
  `docs/devsecops/ci-cd.md` §3) on `37d14e2..21370fd`, all 40 files of #29 including
  `api/chat.py`, the chat-limit functions, migrations 0028/0029 and `GET /cities`.
  **7 findings** (5 Minor, 2 marked unverified by the CLI), all handled in #32:
  1. `chat.py` cleanup: a second cancel during the stream's close skipped the settlement (slot
     left taken, tokens not counted) — fixed: the settlement is its own task, scheduled before
     any await; test fails on the old code, passes now.
  2. (unverified) same path through AnyIO's cancel scope — covered by the fix of 1.
  3. (unverified) a client that stops reading could keep an answer past the 120 s stale
     window, so its late release would lower another answer's count — recorded, not changed
     (accepted by the Architect, 2026-12-20):
     an answer is at most `LEASE_LLM_MAX_TOKENS` (600) tokens, a few KB of events, below the
     server's write buffer, so a send does not block on a slow reader; the model wait has its
     60 s deadline; the release never goes below zero.
  4. `trim_passage`: a matching line longer than the limit was skipped for a short footer —
     fixed: a window of that line around the match; test.
  5. `chat_eval`: 48000 matched in 48000.5 — fixed (decimal part excluded); test.
  6. `test_openai_compatible`: the connect-cancel test depended on timing — fixed with events.
  7. Migration 0028 grants `lease_app_rw` SELECT/INSERT/UPDATE on `app.chat_limit_state`,
     against the `.coderabbit.yaml` rule "changes go through SECURITY DEFINER functions" —
     recorded as F-124, not changed: it is the design of `app.rate_limit_state` (0006,
     Phase 3a), own-rows RLS, no contract data. Architect decision 2026-12-20: keep (§4).

### P-19F — Frontend: admin screens on the real admin API — 2026-12-20
- Branch `feat/frontend-admin-real` from `origin/main`. Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` ("Used by the frontend (P-19F)") and this entry. No new
  dependency.
- Admin port now returns `ApiResult`; the real client `src/api/admin.ts` serves every build, the
  mock only `VITE_ADMIN_MOCK=1` in development (bundle check green). `ApiResult` gained
  `forbidden` (403) and `conflict` (409).
- Screens: confirmation queue (city and number in one request, suggestion and number reading with
  page and confidence, refresh after success, neutral 409), needs-attention tab, cities (create,
  rename, add variants, activate/deactivate with a confirmation step; UNASSIGNED read-only),
  users (activate/deactivate with a confirmation step, set cities; 409 last manager), contract
  detail status badge with the renewing contract linked only when `renewed_by` is returned, and
  the version list for `contract:assign_city`.
- Verification: see the PR. E2E scenarios 11 (confirm flow) and 12 (city deactivation) on the
  separate compose project `lease-rag-e2e` (port 55432), stopped afterwards.
- New: F-121, F-122 (first numbered F-119, F-120, which main already used; renumbered).
- Update 2026-12-20: merged main (#26); optional «يجدد عقد رقم» field (`renews_contract_id`) on the confirm form; images built under the compose project tag (`lease-rag-e2e-api:local`), never `lease-rag-api:local`.

### P-22F — Frontend: Deraah branding — 2026-12-20
- Branch `feat/frontend-branding` from `origin/main`. Changed only `frontend/`,
  `docs/design/frontend-api-needs.md` §1 and this entry. Design read from the Figma file
  (frames 01 login, 02 chat) with the Figma MCP.
- Brand colours as CSS variables (`--brand` … `--white`); the old accent maps onto them. Every text
  pair ≥ 4.5:1 (lowest 4.9:1); axe colour-contrast passes on every screen.
- Cairo self-hosted (F-129). Shell: black sidebar on the right with logo and menu; top bar with
  name, city chips, outlined logout and server status; pink primary buttons; citation chips with a
  pink outline.
- Login (frame 01): black panel with logo and tagline, card with logo, user name, password, pink
  «دخول». Posts to `POST /api/auth/login` (assumed contract, F-128); one message for unknown user
  and wrong password; the password field is cleared after a failure and never stored. The
  development picker is shown only on a Vite development server, without "No-city user" (kept
  for the API and tests).
- Logo never committed: loaded from `/branding/logo.svg` (`frontend/public/branding/`, git-ignored;
  how to place it: `frontend/BRANDING.md`); missing file → text «درعة · DERAAH» in the same block.
- axe (now run with the Cairo font) flagged WCAG 2.5.3 label-in-name on two admin buttons: the
  visible text «تعديل الاسم» / «تعديل المدن» was not inside the accessible name. Names now start
  with the visible text («تعديل الاسم لمدينة …», «تعديل المدن للمستخدم …»).
- Verification: Vitest 183 passed; ESLint, tsc, check:bundle, check_docs OK; E2E 20/20 on
  compose project `lease-rag-e2e` (image `lease-rag-e2e-api:local`), axe 0 violations on every
  screen. Stack and Vite stopped.
- New: F-128 (resolved by #37), F-129 (first F-127 and F-128; #35 uses F-127).
- Update 2026-12-20: merged main (#34, #35, #37). Kept the branded login and took #37's
  change-password step into the branded shell: with `must_change_password` only the step (no
  menu, no other screen) is shown; a wrong current password keeps the session; lockout (429) and
  policy (422) messages; the «تغيير كلمة المرور» link in the top bar. One `passwordLogin` (empty
  200 accepted).
  Vitest 193 passed. E2E on compose project `lease-rag-e2e` (API on 127.0.0.1:8010, because 8000
  was held by a process this session did not start): development-login stack 21 passed (password
  spec skipped there); then the same stack with `LEASE_PASSWORD_LOGIN=true` (local override file)
  and a temporary password set through the admin API for the synthetic `city_b`: #37's
  `password.spec.ts` passed (its label lookups made exact: «كلمة المرور الجديدة» also matched the
  confirm field). Stack, Vite and the temporary-password file removed.

### P-21F — Frontend: chat on the real API (POST /api/chat, SSE) — 2026-12-20
- Branch `feat/frontend-chat-real` from `origin/main`; merge after PR #30 (the backend chat).
  Changed only `frontend/`, `docs/design/frontend-api-needs.md` §5 and this entry.
- `src/api/chat.ts` behind the chat port: POST with the session cookie, body
  `{messages:[{role, content}]}` trimmed client-side (10 turns, 2,000 characters each, 8,000 in
  all; oldest dropped first; only questions with a complete answer are sent as history). The
  stream is read with fetch + ReadableStream; `delta`, `citations`, `done`, `error` are checked
  field by field, unknown events ignored, a malformed event fails the answer and nothing of it is
  shown. Text is rendered as plain React text nodes.
- UI: citation chips open the existing panel (passage, city, page, link to the contract; F-125);
  Stop aborts the request; input disabled while two answers are in flight; 401 → login, 403 /
  422 / 429 / 503 → neutral messages (no echo, no retry); a broken stream keeps its text marked
  incomplete. History in component state only, gone at logout.
- The mock is used only with `VITE_CHAT_MOCK=1` on a development server; bundle check green.
- F-121: the users screen reads `GET /api/cities` with `user:manage_cities` (PR #30); the
  removal-only fallback is gone (the F-121 row is left as it is on main; resolved by #30 + this).
- E2E: 20 passed (new 17: cited answer and the "no information" answer) on compose project
  `lease-rag-e2e`, API image `lease-rag-e2e-api:local` built from PR #30 with
  `LEASE_LLM_PROVIDER=fake` set in a local override file (not committed). Stack and Vite stopped.
- New: F-125 (first F-124, which main now uses; renumbered), F-126.
- Update 2026-12-20: merged main (#29, #32). The CI e2e failure: `/api/chat` answered 404 (the
  PR's merge preview had no chat route then); with main it answers 503 there (no chat model,
  F-126). E2E 8 and 17 now handle the 503 with the neutral message. Contract re-checked against
  main: same four events and fields; the no-information sentence and the per-sentence citation
  filter are server-side only, and the UI shows nothing but the `delta` text it receives. E2E on
  main's API: 19 passed, 1 skipped both without a model (17's answer part skipped) and with the
  FakeProvider (scenario 11 skipped: the earlier run had already confirmed the only waiting
  contract). Stack and Vite stopped.

### P-20F — Frontend: accessibility and admin E2E hardening — 2026-12-20
- Branch `feat/frontend-a11y` from `origin/main`. Changed only `frontend/` and this entry.
- New dev dependency, approved by name for tests only: `@axe-core/playwright` 4.14.1 (MPL-2.0;
  its one dependency `axe-core` 4.14.1 is MPL-2.0 too). `npm audit --audit-level=high`: 0.
- `e2e/a11y.spec.ts`: axe (WCAG 2.1 A/AA tags) on login, contracts list, detail, search with
  results, chat shell, the four admin tabs, the admin detail with versions, and two open states
  (confirmation step, city editor). Serious or critical violations fail the test. Before and
  after: 0 violations on every screen.
- Fixes axe does not see: the confirmation step keeps focus inside (Tab and Shift+Tab cycle) and
  focus returns to the opening button on cancel or after an edit form closes; inputs get the
  visible focus ring; form control edges at 4.2:1 (WCAG 1.4.11; the old border was 1.3:1).
- E2E 13 to 16: users (grant and remove a city, deactivate with confirmation and focus return,
  re-activate; 409 last_manager message asserted when it occurs), self-change refusal,
  needs-attention rendering, versions only with `contract:assign_city` (user A: no request, the
  API refuses). Run on compose project `lease-rag-e2e` with images `lease-rag-e2e-api:local`
  and `lease-rag-e2e-embedder:local`: 19 passed after the CodeRabbit fixes (scenario 14 had
  skipped because it counted rows before the list loaded). Stack and Vite stopped.
- After a successful change the list reloads and the row is rebuilt: focus moves to the outcome
  message (`DoneNotice`, `role="status"`, `tabIndex=-1`) instead of falling to the page.

### P-16 — local embeddings, hybrid search, renewal links, concurrency harness — 2026-12-17
- Three stacked pull requests. Plan and results: `docs/design/phase6-plan.md`; model choice
  [ADR-0013](docs/adr/0013-local-embedding-model.md).
- **PR-1, branch `feat/phase6-embeddings`**: spike (bge-m3, multilingual-e5-base, e5-small; 68
  synthetic questions incl. 20 paraphrases); ADR-0013 (e5-small, 384 dims) and the ADR-0011
  addendum; `Dockerfile.embedder` + compose service `embedder` on the internal network `embed`;
  migration 0025 `app.chunk_embeddings`; loader embeds before promoting; `backfill_embeddings`;
  CI job `embedder-image` (non-root, smoke with no route out, Trivy) in `ci-summary`.
- Verification: unit 344 passed; DB tests on compose project `lease-rag-p16` (port 55434); local
  embedder smoke run (healthy, 401/422, no route out, no text in the log, uid 10001).
- **PR-2, branch `feat/phase6-hybrid-search`**: migration 0026 `search_keys` (F-108); hybrid
  search (keyword + vector under RLS, RRF in Python, settings `search_*`); keyword-only fallback;
  evaluation modes keyword/vector/hybrid with 20 paraphrases; seed phrases for E2E (item F);
  compose tool `backfill-embeddings`. GIN index kept by the Architect's rule (F-93). Results:
  phase6-plan.md section 9. New: F-117, F-118.
- **PR-3, branch `feat/phase6-renewal-links`**: migration 0027 (`authz.link_renewal`,
  `authz.confirm_renewal`, unique index); confirmation field `renews_contract_id`; harness
  `tests/db/concurrency.py` with seven races. F-105 and F-110 resolved; new F-119, F-120. Results:
  phase6-plan.md section 10.
- Images: no new base image (the pinned `python:3.12-slim` and `pgvector/pgvector:pg17`).
  Downloads approved by the project lead on 2026-12-17: PyTorch CPU, sentence-transformers,
  three model revisions (spike), e5-small again at image build.

### P-18F — Frontend: newer-version notice (F-113, frontend part) — 2026-12-17
- Branch `feat/frontend-newer-version` from `origin/main` after PR #20. Changed only `frontend/`
  and this entry. No new dependency.
- `newer_version_pending: true` on a search result or on `GET /api/contracts/{id}` shows
  «توجد نسخة أحدث لم تُعالج بعد» as text with `role="note"` (`NewerVersionNotice`): next to the
  result, and at the top of the detail under the heading. `false`, missing, or any non-boolean
  value shows nothing. The search parser now treats the field as optional (a malformed value no
  longer rejects the whole answer); the detail parser reads it the same way.
- Verification: ESLint, tsc (app and e2e), Vitest 95/95, build, `check:bundle`, `npm audit
  --audit-level=high` (0). No dev stack started; the e2e suite was not run (no e2e scenario changed).
- F-113 (§6): this is its frontend part (notice on search results and contract detail). The row
  in §6 is left unchanged for the Architect to update.

### P-15 review of #21 (8 CodeRabbit findings after "Update branch") — 2026-12-17
- Branch `feat/phase5b-admin-api`, merged into `feat/phase5b-measurement-ci` (#22).
- 30316d4: every route binds its dependency with `scope="function"`, so the commit happens before
  the response (admin routes and the other routes that write audit or rate-limit rows).
- 65f3f85: one advisory lock serializes deactivations and role removals; `last_manager` → 409.
- 6cb9ec3: `authz.assign_contract_city` refuses a contract without a confirmed number.
- 87a946f: deactivation deletes the user's sessions. 41eeb83: city PATCH with no effect → 422;
  a readback with no row → 404. bcf6293: docs name `authz.confirm_contract`.
- Verification: full suite on `lease-rag-p15`, 914 passed; ruff, mypy and check_docs clean.

### P-15 — current versions, registration, admin API, statuses, measurement — 2026-12-16
- Three stacked pull requests; none merged. Plan: `docs/design/phase5b-plan.md`.
- **PR-1, branch `feat/phase5b-current-version`** (A, B, G):
  - Migrations `0022_current_version.sql` (current run and version, attention mark, guard
    trigger, loader and job-function privileges, page update) and
    `0023_registration_item_guard.sql` (`enqueue_document` for new items, `enqueue_version`).
    Neither is destructive.
  - `ingestion/loader.py` (sets the current run and version, the attention mark, pages follow
    the current run), `ingestion/register.py` (`--item`, `--replaces-etag`),
    `infrastructure/repositories.py` and `api/search.py`, `api/contracts.py`
    (`newer_version_pending`, page count of the current version),
    `infrastructure/backfill_search_text.py` (new), `search/text.py` (`chunk_search_text`),
    `dev/seed.py`, `dev/evaluation.py`, `scripts/ci/ingest_smoke.sh`.
  - Tests: see phase5b-plan.md section 12. Policy list, function count and snapshot updated.
  - Verification: 840 tests passed, coverage 90.9%; Ruff, mypy, ShellCheck, project Semgrep
    rules, check_docs clean; smoke run OK twice on one database; evaluation unchanged
    (0.67 / 1.00 / 1.00 / 1.00).
  - Resolved: F-88, F-89, F-90, F-95, F-97. New: F-100 to F-102 and F-111 (F-111 was
    numbered F-99 until main's F-99, from P-17F, was merged).
  - An existing development database: run the backfill step once after `migrate` (README), or
    recreate the database.
- **PR-2, branch `feat/phase5b-admin-api`** (C, D), stacked on PR-1:
  - Migration `0024_admin_confirmation.sql` (not destructive): `contracts.number_confirmed_at`
    and `_by`, `cities.is_active`, column privileges and two policies for the definer role,
    functions `authz.confirm_contract`, `is_renewed`, `list_cities`, `update_city`,
    `list_users`, `update_user`.
  - `api/admin.py` (new): `GET /admin/pending`, `POST /admin/pending/{id}/confirm`,
    `GET /admin/needs-attention`, `GET /cities`, `GET`/`POST /admin/cities`,
    `PATCH /admin/cities/{id}`, `GET /admin/users`, `PATCH /admin/users/{id}`.
    `api/contracts.py`: derived `status`, `renewed_by`, `GET /contracts/{id}/versions`.
    `api/deps.py` (`require_any_permission`), `api/errors.py` (`error_response`),
    `infrastructure/admin_repository.py` (new), `infrastructure/repositories.py`,
    `dev/seed.py`, `dev/data.py` (two end dates).
  - Tests: `tests/db/test_api_admin.py` (new, 54 cases); the test reset restores numbers,
    renewals, end dates and cities. Policy list, function count, snapshot, route declarations.
  - Verification: 894 tests passed, coverage 91.7%; Ruff, mypy, project Semgrep rules,
    check_docs clean.
  - `docs/design/frontend-api-needs.md` records where the routes differ from §2 to §4.
  - New: F-103 to F-106.
  - Follow-up 2026-12-16: F-104 decided and applied (§4, §6): migration 0024 restates
    `authz.assign_contract_city`, `move_contract` and `grant_city` with the active-city check
    and narrows the loader's city policy; four tests. Tests ran on a database of this branch's
    own (compose project `lease-rag-p15`), not on `lease-rag-db-1`.
- **PR-3, branch `feat/phase5b-measurement-ci`** (E, F), stacked on PR-2:
  - `dev/loadgen.py` (1,000 synthetic contracts, 50,000 passages, for a separate database) and
    `dev/measure_search.py` (p50/p95 of `POST /search` and of the statement under
    `EXPLAIN (ANALYZE, BUFFERS)`, as a city user and as a read-all user). Numbers and plans:
    phase5b-plan.md section 14.
  - `infrastructure/repositories.py`: the ranking part of the search statement is one pass
    (F-107). Same results; recall unchanged (0.67 / 1.00 / 1.00 / 1.00).
  - `.github/workflows/ci.yml`: job `e2e` (not in `ci-summary`). `.coderabbit.yaml` (new).
    `docs/devsecops/ci-cd.md`.
  - Tests: `tests/db/test_loadgen.py`, `tests/unit/test_measure_search.py`.
  - Verification: 903 tests passed, coverage 89.7%; Ruff, mypy, project Semgrep rules,
    actionlint, zizmor, check_docs clean.
  - F-93: measured, decision proposal in the plan. F-76: done. New: F-107 to F-109.
  - CodeRabbit reviewed #21 only (13 threads and 3 points in the review body, covering PR-1
    and PR-2 code); #20 and #22 got "review limit reached". 13 points fixed (commits `848ce8a`
    and `ec290ef` on PR-1's branch, `4fc8740` and `89ffca6` on PR-2's), 3 answered without a change (F-110).
    Every thread is answered and resolved. Among the fixes: two loaders that finish two versions
    of one contract together are serialized by an advisory lock (it was possible for the lower
    version to stay current); `renewed_by` under read-all is audited (F-103).
  - Started and removed: the compose project `lease-rag-perf` (one database container, its
    volume and networks). No image was pulled.
  - Follow-up 2026-12-16: `origin/main` (PR #18) merged into the three branches. Main's F-99
    (P-17F) kept; this prompt's F-99 renumbered F-111 everywhere. Architect decisions recorded
    in §4 (F-104 applied in PR-2; F-105, F-108, F-110 for P-16; F-94 approved; F-112 accepted
    for development only). Tests ran on compose project `lease-rag-p15` (port 55433), not on
    the shared `lease-rag-db-1`.
  - CodeRabbit reviewed #20 (9 threads, all answered and resolved): a real break fixed —
    main's frontend search parser refused the new `newer_version_pending` field, so every
    non-empty search would have shown an error (minimal fix under `frontend/`, `cc5e526`); the
    loader reads the contract after the lock, `ingest.finish_job` checks the lease on the wall
    clock, the lock test is scoped (`6236d3f`); identifying values indexed once per run; docs
    (`fbd6279`). F-97 records its difference from the §4 row for the Architect; new F-113.
  - CodeRabbit reviewed #22 after the limit (5 threads, 7 points in the body; review in
    Arabic per `.coderabbit.yaml`). Fixed: the city row is locked (`FOR SHARE`) while it is
    checked as active in `grant_city`, `assign_contract_city`, `move_contract`,
    `confirm_contract` and `update_user`; the confirmation audit ignores a suggestion of an
    inactive city; versions read only through read-all are audited from the reading statement;
    percentile by `ceil`; city names reset in two steps; API document example and wording;
    parser test for `true`. Answered without a change: API and frontend ship together (one
    repository, one release); HANDOFF entry length (protocol); old-loader rollback (F-113).

### P-17F — Frontend: real search client for POST /api/search — 2026-12-15
- Branch `feat/frontend-search-real` from `origin/main`. Draft PR, to merge after PR #17 (the
  endpoint). Changed only `frontend/`, `docs/design/frontend-api-needs.md` §9, and this file. No new
  dependency. PR #17's `src/lease_rag/api/search.py` was read as the contract, not merged.
- `frontend/src/api/search.ts`: `RealSearchClient` (POST `/api/search`, same origin, query in the
  JSON body only) and `parseSearchResponse` (type guards; a missing, mistyped, or unknown field
  makes the whole answer an error, never rendered). `ApiResult` gained `invalid` for `422`; the
  screen says «عبارة البحث غير صالحة.» without the query. `429` asks to wait, no retry.
- Wiring: every build uses the real client; `VITE_SEARCH_MOCK=1` on a development server selects
  the mock (`frontend/e2e/README.md`). The production bundle still has no mock (`check:bundle`).
- Highlights: an `end` past the snippet is clamped; negative, inverted, empty, overlapping ranges
  and edges inside a surrogate pair are dropped. Tested with an emoji before a highlight.
- E2E scenario 6 now checks the real endpoint (body only, query out of URL/history/title, results
  only in A's cities) and is skipped on `404`/`405`. Not run: no dev stack with PR #17 (F-99).
- 2026-12-16, after the PR #17 merge: merged `origin/main`; the e2e suite ran 10/10 against an API
  built from main (scenario 6 ran, empty results: no ingested chunks, F-99). Started and then
  removed `lease-rag-api-1` and the Vite dev server; `lease-rag-db-1` was reused, not touched.
- 2026-12-16, CodeRabbit round 2: a 200 body that is not JSON now keeps the header request ID;
  scenario 6 asserts the rendered rows. A re-run on the shared `lease-rag-db-1` failed (it had been
  restarted by another session on a newer branch; `/contracts/{id}` gave 500), so the suite ran on
  an isolated stack instead: `docker compose -p lease-rag-e2e` with `LEASE_DB_PORT=55432`
  (db, migrate, seed, api, ingest stages, loader, register), 10/10 passed, then
  `down -v` for that project only. The shared database was not touched.
- Verification: lint, tsc (app and e2e), Vitest, build, `check:bundle`, `npm audit
  --audit-level=high`, `check_docs.py` — all pass.
- Questions for the Architect: F-99 (§6). F-72's open points are answered by PR #17 (Arabic
  `city_name`, UTF-16 offsets, 30/min); the row is left for the Architect to close.

### P-14 fixup — three CodeRabbit threads on #16 and #17 — 2026-12-16
- Branches `feat/phase4-ingestion` (PR #16) and `feat/phase5a-search` (PR #17, with #16 merged
  in, not rebased). Not merged.
- #16, `src/lease_rag/ingestion/fields.py` `suggest_city`: the location value is split into words
  on every punctuation mark and a city counts as whole words (also after the letter waw); two
  cities followed by a comma no longer give the first one. Tests in
  `tests/unit/test_ingestion_text.py`.
- #17, `scripts/ci/ingest_smoke.sh`: the counts use the IDs of the document versions submitted in
  the run (found by content hash), not file names. The script also registers a changed copy of
  its first file and checks that this version is loaded but not counted. A second run on the
  same database passes (all answers `duplicate`).
- #17, `src/lease_rag/search/text.py`: the folding of its own is removed; terms come from
  `ingestion.normalize.normalize_search` applied to each whole word, then lower case. Tests:
  presentation forms, a letter with a combining mark, highlights on the shown text
  (`tests/unit/test_search_text.py`); a presentation-form query over an ingested contract
  (`tests/db/test_ingest_pipeline.py`).
- Verification: 825 tests passed, coverage 90.8%; Ruff, mypy, ShellCheck clean; smoke run OK
  twice; evaluation unchanged (recall@1/@3/@5/@10 = 0.67 / 1.00 / 1.00 / 1.00, 48 questions).
- Existing development databases: chunks loaded before this change keep their stored search
  text. For the synthetic set the terms are the same; recreate the database to be sure.

### P-14 PR-C — Phase 5a: Arabic keyword search, evaluation, provider ports — 2026-12-15
- Branch `feat/phase5a-search`, created from `feat/phase4-ingestion` (PR #16, not merged): until
  #16 is merged the pull request against `main` also shows PR-B's commits. Not merged.
- Changed files: `migrations/0020_chunk_search.sql`, `0021_search_rate_limit.destructive.sql`;
  `src/lease_rag/search/text.py` (terms, query terms, snippets); `infrastructure/repositories.py`
  (`search_chunks`); `api/search.py`, `api/deps.py` (a route's own limit), `main.py`, `config.py`,
  `.env.example`; `ingestion/loader.py` and `dev/seed.py` (write `search_text`);
  `ports/llm.py`, `providers/` (fake provider); `dev/evaluation.py`; tests
  (`tests/unit/test_search_text.py`, `test_providers.py`, `test_evaluation.py`,
  `tests/db/test_api_search.py`, additions to `test_ingest_pipeline.py`, route and migration
  lists); `pyproject.toml` (Ruff ignore for Arabic test data); docs (phase4-plan §13, README,
  database-security status, ADR-0010 addendum, frontend-api-needs §9 backend note).
- Security snapshot: no change against PR-B (no new grant, policy, or function).
- Recall on 12 synthetic contracts, 48 questions (expected contract and page): recall@1 0.67,
  recall@3, @5 and @10 1.00; lookup 0.88 / 1.00; clause 0.46 / 1.00; text layer 0.69 / 1.00;
  scanned 0.62 / 1.00. Limits of this measure: phase4-plan §13.
- Deviations from the prompt: permission `contract:read` instead of `chat:query` (§4 decision);
  search limit 30 per minute (§4 decision); the embeddings table stays deferred as asked.
- Verification run (local): see the pull request. Findings F-93 to F-96.
- Existing development databases: chunks loaded before 0020 have no search text; recreate the
  database (README). Registering the same files again does not help (`duplicate`).
- CodeRabbit on PR #17: 17 inline comments (8 major), 5 findings in the review text, 1 note.
  Fixed in PR-B's branch (its files): 6. Fixed here: current-version selection in search,
  evaluation (the loader's store, a name per content, own worker label, a note when nothing was
  ingested), non-ASCII case and NFKC in search terms, the OCR prerequisite of one test, the
  search limit in the API's compose environment, the wrong backfill instruction. Second
  review (3 inline, 3 findings): a test whose last step changed nothing (fixed, it now moves
  the rows and still passes), the evaluation reports no recall unless all its contracts are
  loaded, the README names the real environment of the evaluation. Architect decisions on
  F-97 and F-98 recorded in §4: F-98 built and tested; F-97 open, Medium, blocks real data.
- Questions for the Architect: F-93 (index not usable under RLS: which option), F-94 (approve
  the destructive-named migration 0021), F-96 (what the next evaluation should measure), F-97,
  F-98.

### P-14 PR-B — Phase 4 ingestion on synthetic contracts — 2026-12-15
- Branch `feat/phase4-ingestion` from `main` (`249a0ac`); `origin/main` merged in (PR #12, #13).
  Pull request opened, not merged.
- Changed files: `docs/design/phase4-plan.md` (plan, then results §12); `requirements/ingest.in`,
  `ingest.txt` (new), `dev.in`, `dev.txt`; `src/lease_rag/dev/fonts/` (Amiri + OFL), `dev/synthetic.py`,
  `dev/synthetic_words.py`; `src/lease_rag/ingestion/` (`normalize`, `reading_order`, `fields`,
  `stage_a`, `steps`, `sandbox`, `loader`, `register`); `infrastructure/pg.py` (ingest and fetch
  settings); `migrations/0019_enqueue_document.sql`; `docker/postgres/initdb/10-bootstrap.sh`,
  `scripts/dev/init-env.sh`, `.ps1` (`LEASE_DB_FETCH_PASSWORD`); `Dockerfile.ingest`, `.dockerignore`,
  `compose.yaml` (stage-a0/a1/a2, loader, register, two volumes); `tests/fixtures/synthetic/`
  (ground truth of 4 synthetic contracts; the PDFs are generated by `tests/conftest.py`, not
  committed); tests (`tests/unit/test_ingestion_text.py`,
  `test_ingestion_stage_a.py`, `test_synthetic.py`, `test_compose_sandbox.py`,
  `tests/db/test_ingest_pipeline.py`; catalogue, counts, and snapshot updated);
  `.github/workflows/ci.yml`, `scripts/ci/ingest_smoke.sh`; `.github/dependabot.yml`; `pyproject.toml`
  (scoped Ruff ignores for Arabic text, mypy overrides for untyped PDF libraries); docs (README,
  ADR-0011 addendum, database-security status and OPEN-23/24, ci-cd).
- Dependabot: docker entry ignores python minor/major (ADR-0011); digest/patch updates kept. Replaces the one-off `@dependabot ignore` on PR #9.
- Verification run (local, `lease-dev` container, Python 3.12, PostgreSQL 17 from `compose.yaml`):
  `ruff check .`, `ruff format --check .`, `mypy` clean; `pytest` 700 passed, coverage 93 %
  (before the last two small changes; rerun before the push, see the PR); `check_docs` OK;
  actionlint, zizmor, ShellCheck clean; `scripts/ci/ingest_smoke.sh` OK on the real containers
  (2 synthetic contracts, 6 pages, 18 chunks, 0 verified fields; each sandbox: network `none`,
  read-only root, uid 10001, no credential variable, no route to `db`).
- CodeRabbit on PR #16: 13 comments (2 major, 11 minor; the last one: fixtures are generated aside and compared before the PDFs are copied), all valid, all fixed in the PR: missing
  PDF fixtures (now generated), loader exits when its connection is lost, one heartbeat clock per
  job and a sleep bounded by the renewal interval, `enqueue_document` retries when the contract's
  city changes during registration, the register tool stores the hashed bytes through a unique
  temporary file, bounded result read, a removed job directory does not stop a sandbox, no city
  suggestion when two cities are named, smoke assertions scoped to its two documents, lock-file
  order in the README.
- Existing development databases must be recreated once (`down -v`, delete `.env.dev`, start at
  step 1 of the README): `lease_fetch` gets its password only when the database is first created.
- Not done / deferred: Graph fetcher (Phase 4b, OPEN-17/18); per-job sandbox mounts (F-80);
  contract flag on a new version (OPEN-24); search, evaluation, provider ports, `/api/search` (PR-C).
- Questions for the Architect: OPEN-23 (provisional contract numbers), OPEN-24 (version flag),
  F-79 (authorize the `CLAUDE.md` phase line), F-80 (accept or design per-job isolation).
- Follow-up (Architect prompt of 2026-12-15, same PR). The CI failure named in the prompt was the
  first run (`f239f73`): 27 tests needed the synthetic PDFs, which `.gitignore` keeps out of the
  repository; fixed in `0c83dda` (generated by `tests/conftest.py`); the three runs after it were
  green. Decisions recorded in §4: F-80 accepted for development and a release blocker; F-79
  authorized (the `CLAUDE.md` phase line now says Phase 4, that line only); F-83 accepted, new
  images pinned by digest and named before the pull; 52 files accepted; OPEN-23 and OPEN-24 stay
  open for the project lead (decided afterwards, see below).
- CodeRabbit's four reviews also carried 13 findings in the review text, outside the inline
  comments; they had not been answered. Fixed: a label of its own for every loader process, a
  scratch directory per attempt, removal of abandoned scratch directories, a compose network
  without a route out for the loader and the register tool, a result read that cannot block or
  follow a link (and the test CodeRabbit asked for), the README reset command that works with an
  old `.env.dev`. Not changed, recorded in F-84 and F-88 to F-91, each answered on the PR.
- CodeRabbit's review of these commits: 2 inline comments (1 major), 1 test note, 1 finding;
  all valid, all fixed (F-87).
- CodeRabbit's review of PR #17 (stacked on this branch) had six comments on this PR's files,
  all valid, fixed here: the step process keeps the OCR thread limit; results are published
  through an exclusively created temporary file; a file-attachment annotation counts as an
  embedded file; no text layer is used when the two parsers disagree on the page count; an
  OCR page text over the limit fails the job instead of being cut; the smoke script refuses a
  database that holds other versions of its files and waits for the scratch cleanup.
- OPEN-23 and OPEN-24 were then decided by the project lead (§4, database-security.md);
  documentation only here. The current `DOC-…` handling does not contradict OPEN-23: the
  provisional number stays, the read number is an unverified field, duplicates are found by
  content hash, and nothing links a renewal. What the decisions need and does not exist: F-92.
- Recreate an existing development database once (also in the README):
  `docker rm -f $(docker ps -aq --filter label=com.docker.compose.project=lease-rag)`, then
  `docker volume rm lease-rag_lease-rag-pgdata lease-rag_lease-rag-store lease-rag_lease-rag-scratch`,
  check that `docker volume ls -q --filter name=lease-rag_` prints nothing, delete `.env.dev`,
  start at step 1.
### P-16F — Frontend: Playwright end-to-end checks against the local dev stack — 2026-12-15
- Branch `feat/frontend-e2e` from `origin/main` after the PR #14 merge (`7126b4c`). PR opened, not
  merged. Changed only `frontend/` and this file.
- Dependency: `@playwright/test` 1.66.0, exact pin, devDependency; license Apache-2.0 on npm (also
  `playwright` and `playwright-core` 1.66.0, Apache-2.0). Approved by name in the prompt. Browser:
  Chromium headless shell via `npx playwright install chromium`, no system packages.
- Built: `frontend/playwright.config.ts` (Chromium, 1 worker, no retries, locale `ar`, no
  web server start), `frontend/e2e/` (10 scenarios, own `tsconfig.json`, README), script
  `test:e2e`; Vitest limited to `src/**/*.test.*`; `frontend/.gitignore` for Playwright output;
  traces and screenshots only on failure. Not wired into CI. User names come from environment
  variables only; the development login has no password, so no `E2E_PASS_*` value is used.
- Run: all 10 scenarios passed in headless Chromium against the development API and the Vite dev
  server: shell RTL/`ar` and no request outside localhost; A sees only A's cities; detail with
  Arabic-Indic digits; another city's ID, an unknown UUID, and a malformed ID give one identical
  view, API `404`; security headers (`Cache-Control: no-store`, `nosniff`, `no-referrer`, CSP,
  `Permissions-Policy`, `X-Request-ID`); search query not in URL, history, or title, markup shown
  as text, 500-character limit; menus and admin tabs follow `/me` permissions (presentation
  only, the server is the gate); keyboard path login → menu → chat chip → Escape returns focus;
  logout → `/api/me` `401`, protected routes and back show no contract data; one failed login
  (inactive user) with the generic message.
- Stack: the database of the main checkout's compose project was running and was reused;
  `api` was started there with `up --no-deps` (no `worker`, `migrate`, `seed`), then stopped and
  removed. The Vite dev server on port 5173 was a process left from P-15F (F-75); it was stopped.
- Verification run (local): ESLint, `tsc --noEmit` (app and e2e), Vitest 57 tests,
  `vite build`, `npm run check:bundle`, `npm audit --audit-level=high` (0), `npm run test:e2e`
  (10 passed), `check_docs.py`.
- Architect decisions recorded in §4: F-72 (search contract accepted as a proposal, 30 searches
  per minute per user) and F-69 (chat gated by `contract:read` / `contract:read_all`).
- Not done / deferred: e2e in CI; checks against a real authenticator (ADR-0012).
- Questions for the Architect: F-75, F-76 (§6).

### P-15F — Frontend: contract detail, search screen (mock), mocks out of production, UI states — 2026-12-15
- Branch `feat/frontend-search-detail` from `origin/main` (`cffd5f7`). PR opened, not merged. Changed
  only `frontend/`, `docs/design/frontend-api-needs.md` (§7, §8, new §9), and this file. No new
  dependency.
- Built: contract detail `/contracts/:id` on `GET /api/contracts/{id}` (only the returned fields;
  client-side UUID check, a malformed ID shows the same not-found view as a `404` without a
  request; `401` to login; `429` message, no retry; other errors generic with the request ID);
  list rows link to it; search `/search` behind a `SearchClient` port with a development mock
  (query in the POST body only, trimmed, 500 characters with a counter, one request in flight,
  plain-text snippets with offset highlights, no score); typed ports (`frontend/src/ports/`) that
  load the admin, chat, and search mocks only when `import.meta.env.DEV`; production shows
  «غير متاح بعد»; loading (`aria-busy`), empty, error states and live-region counts on the
  contracts list, detail, search, and admin screens.
- Proposed contract `POST /api/search` written in `docs/design/frontend-api-needs.md` §9
  (proposed — backend may adjust).
- Verification run (local): ESLint, `tsc --noEmit`, Vitest 57 tests in 8 files (37 earlier tests
  kept green), production bundle test `src/test/bundle.test.ts` (`npm run check:bundle`; run by
  CI's `npx vitest run`; shown to fail on a development build), `vite build`,
  `npm audit --audit-level=high` (0), `check_docs.py`.
- Dev stack check (F-71): the Chrome automation extension was not connected, so the check ran over
  HTTP through the Vite dev server's `/api` proxy, not in a browser. Port 5432 was held by the
  main checkout's database, so `api` was started there with the README compose command (no
  `worker`, `migrate`, or `seed`), then stopped and removed. Results: page served; dev login
  `204`; `/me` as City user A; list of 5 contracts; detail `200` with `page_count`; unknown ID,
  malformed ID, and another city's contract all `404` with identical bodies apart from the
  request ID; logout `204`, then `/me` `401`.
- Not done / deferred: rendering in a real browser; real search, admin, and chat endpoints.
- Questions for the Architect: F-72 to F-74 (§6).

### P-14F — Frontend: admin screens and chat shell, frontend only — 2026-12-15
- Branch `feat/frontend-admin-chat` from `main` (`e41b556`). PR opened, not merged. No file outside
  `frontend/` changed except `docs/design/frontend-api-needs.md` (asked for by the prompt) and this
  file (protocol). No backend, migration, test/db, compose, CI, or secret change.
- Dependency: `react-router` 8.5.4, license verified as MIT on npm; its two transitive packages
  (`cookie-es`, `@remix-run/route-pattern`) are MIT as well. Approved by name in the prompt; no
  other dependency. No external font, script, analytics, or CDN. System fonts only.
- Built: app shell with routes Login (development), Contracts, Admin, Chat; menu and admin tabs
  shown from `GET /api/me` permissions (presentation only, no role-name check); admin pending-city
  queue (suggestion, confidence, confirm/correct), city list with variants and the system city,
  users with their cities and active state; chat shell with a message list, POST-body-only input,
  streaming-ready rendering, citation chips that open a contract page panel (Escape and close
  button return focus to the chip); Arabic-Indic digits and Arabic month names; focus styles,
  labels, table captions, live regions.
- Mocks: `frontend/src/mocks/admin.ts` and `frontend/src/mocks/chat.ts`, all synthetic (contract
  numbers start `SYN-`, users labelled `(تجريبي)` / mock). Every mocked screen shows a visible
  `role="note"` **mock** badge. Missing endpoints and request/response shapes:
  `docs/design/frontend-api-needs.md` (admin queue/assign/cities/users, chat stream, contract page,
  and the missing `chat:query` permission).
- Verification run (local): ESLint, `tsc --noEmit`, Vitest 37 tests in 4 files, `vite build`,
  `npm audit --audit-level=high` (0 vulnerabilities). `check_docs.py` on the repository.
- Not done / deferred: no admin or chat endpoint; chat is a local mock, not a model call; admin
  actions are mock-only and do not persist; no browser check with a real server; `chat:query` is
  not in the permission catalogue; mock modules are still in the production bundle until the
  endpoints exist.
- Questions for the Architect: F-69 to F-71 (§6).

### P-14 PR-A — AGENTS.md for other coding agents — 2026-12-15
- Branch `chore/agents-md`. `AGENTS.md` added (read HANDOFF and CLAUDE first; all CLAUDE.md
  rules apply; frontend agents only under `frontend/` on `feat/frontend-*`; never migrations,
  `src/`, CI, or secrets). `CLAUDE.md`: one pointer line to `AGENTS.md` and the plan pointer fixed
  (F-67), both authorized by P-14. Verification: `check_docs.py`.

### P-13 — Phase 3b: derived tables, jobs, archiving, worker, bootstrap, login abuse limits, CI snapshot report — 2026-12-15
- Branch `feat/phase3b-db` from `main` after the PR #10 merge. PR opened, not merged. No new
  dependency.
- Plan first: `docs/design/phase3b-plan.md` (committed before any code; §12 query plans and §12a
  changes made during implementation added at the end).
- Built: migrations 0009–0018 (archiving columns and trigger; documents and pages per version;
  jobs, runs, fields, chunks; login sources; fixed role catalogue; grants and RLS; changed and new
  `authz` functions; `ingest` job functions; bootstrap functions; aggregated failed-login audit
  in the purge); application (per-source limit and circuit, trusted-proxy rule, `read_all` read
  audit, `archived` field, maintenance worker, bootstrap tool, seed with documents and derived
  rows); CI (snapshot summary, one image build); docs (plan, database-security, rbac and skill,
  ADR-0010 addendum, README, ci-cd; CLAUDE.md phase line only).
- Verification run (local, Windows host, Linux containers): database rebuilt from an empty volume
  (migrate 18, seed); Ruff, Ruff format, mypy; pytest 575 tests (142 unit, 433 on the real
  database), coverage 95.6 %; CI script tests 22; actionlint and zizmor on the workflow;
  `check_docs.py`; `EXPLAIN (ANALYZE, BUFFERS)` of the loader and the contracts list (plan §12).
  CI: see the PR checks.
- Not done / deferred: `chunk_embeddings` (Phase 5); `ingest.enqueue_document` and the fetcher
  (Phase 4); the production bootstrap procedure is written but not run in any production
  environment.
- Questions for the Architect: F-63 to F-68 (§6).

### P-12 — Phase 3a: database, RLS, authz functions, development login, first endpoints — 2026-12-14
- Branch `feat/phase3a-db-authz` from `main` after the PR #8 merge. PR opened, not merged.
  Dependencies added: asyncpg, and the `pgvector/pgvector:pg17` image pinned by digest — both
  approved by name in the prompt. Nothing else.
- Plan first: `docs/design/phase3a-plan.md` (committed before any code; updated in the commits
  that changed it). ADR-0012 (authentication) and the P-12 addendum decisions (OPEN-5, 14, 15,
  20) are recorded in §4 and in the security documents.
- **Development assumptions (none applies to production):** the database is a local container
  without TLS (`sslmode=disable`, port on `127.0.0.1` only); credentials are random values
  generated into the git-ignored `.env.dev`; login is the development login (pick a seeded user,
  no password), which the settings accept only with `LEASE_ENVIRONMENT=development`; the session
  cookie is sent without `Secure` in development only; the users, roles, role-to-permission
  mapping, ten cities, and nine contracts are synthetic seed data, not business decisions; the
  API limit of 120 requests per minute is a placeholder; the seed writes as the table owner by
  lifting `FORCE` inside one transaction.
- Built: `compose.yaml` + bootstrap script (roles, schemas, pgvector); eight migrations; the
  migration runner; the data layer (`Database.user_transaction`, `Database.auth`); session
  service with the `Authenticator` interface and `DevAuthenticator`; the `Requirement`
  dependency (session → transaction with user context → rate limit → permission); Origin check
  for unsafe methods; `/auth/dev-users`, `/auth/dev-login`, `/auth/logout`, `/me`, `/contracts`,
  `/contracts/{id}`; readiness checks the database; purge job; frontend login, user, contracts,
  logout; Semgrep rule `lease-rag-db-access-outside-data-layer`.
- Verification run (local, Windows host, Linux containers): from an empty volume, `init-env`,
  `docker compose up`, `migrate`, `seed`, `api`; Ruff, Ruff format, mypy; pytest 418 tests (119
  unit, 299 on the real database as `lease_app`), coverage 96 %; Vitest 21 tests, ESLint, `tsc`,
  build, `npm audit`; Semgrep rule tests and full scan; Trivy on a clean export; actionlint,
  zizmor; `check_docs.py`; Gitleaks on the branch history. Mapping of tests to T-numbers:
  `docs/design/phase3a-plan.md` §11. CI: see the PR checks.
- Not done / deferred: T27 only in part (automatic assignment has no code path yet); archiving
  (OPEN-5) not built; no write path for contracts; no production bootstrap of the first
  administrator; purge not scheduled (OPEN-12); real authentication (ADR-0012).
- `CLAUDE.md` was edited without an explicit line in the prompt: the phase line, one pointer to
  the plan, and the "Before starting database or infrastructure work" paragraph (it forbade
  what P-12 ordered). The numbered security rules are unchanged (F-58).
- Questions for the Architect: F-49 to F-62 (§6).

### P-11c — CodeRabbit review comments on the P-11 PR — 2026-12-14
- Branch `feat/phase2-skeleton`, same PR as P-11. Not merged. No new dependency. CodeRabbit's
  suggested commits were not applied; the fixes were written and tested here.
- Server log (F-47): the API server starts with `--ws none` (Dockerfile, README), so a WebSocket
  upgrade request is handled as plain HTTP by the application; `QueryStringFilter` on the
  server's loggers removes query strings from their records as a second layer.
- `image-scan`: the non-root check compares only the user part of the image's user, rejects an
  empty value, `root`, and `0` with any group, and tests itself on each run.
- `docs/devsecops/ci-cd.md`: the local Trivy command uses the same file pattern as CI; CodeRabbit
  recorded as an advisory reviewer (not a required check; "commit suggestion" not used).
- `README.md`: the container check command runs with the caller's user and group on Linux.
- Verification run (local): Ruff, mypy, pytest (45 tests, coverage 96 %) as root and as user
  1000; a real server test sends a WebSocket upgrade request with a marker in the query string,
  with WebSocket support off (answer 200, marker absent) and on (server writes its rejection
  line, marker absent); the built image answered the same request as plain HTTP and logged the
  path only; the shell self-test of the non-root check; `check_docs.py`, actionlint, zizmor.
  CI: see the PR checks.
- Gitleaks reported the first version of the new test: it held the public sample value of a
  WebSocket handshake header from RFC 6455 (not a secret). The test now generates the value at
  run time, and `.gitleaksignore` (new) lists that one fingerprint, approved by the project lead
  during the session; no rule was disabled (F-48).
- Questions for the Architect: F-48 (§6).

### P-11b — Decisions on F-40, F-41, F-43, F-45 applied to the P-11 PR — 2026-12-14
- Branch `feat/phase2-skeleton`, same PR as P-11. Not merged. No new dependency.
- F-40: the `vuln-scan` job passes `--file-patterns` so Trivy scans `requirements/runtime.txt` and
  `requirements/dev.txt`; `frontend/package-lock.json` was already detected.
- F-41: the Ruff exclusion for `scripts/ci/` and `tests/ci/` is removed; both files pass Ruff
  (lint and format) and strict mypy, which now also checks them. Behaviour unchanged: the 13
  checker tests pass and `check_docs.py` prints the same result on the repository.
- F-43: new job `image-scan` (build, non-root check, Trivy image), required by `ci-summary`;
  Dependabot `docker` ecosystem for the root `Dockerfile`.
- Image gate, decided by the project lead during the session: the Debian base had 56 HIGH findings
  in operating-system packages, 47 of them without a fix. The base stays Debian; the image installs
  available operating-system updates at build time (clears the 9 fixable ones); the job fails on
  HIGH or CRITICAL **with** a fix and prints the ones without a fix (F-46).
- F-45 item 2: `Cache-Control` is always `no-store`; a handler value is overwritten (new test).
- New design rule: user-supplied text never travels in a URL or query string, only in request
  bodies (architecture §5; idor-prevention skill).
- F-44: README notes for Windows (backend checks in the container; Vitest drive-letter issue).
- Verification run (local): Ruff, mypy (15 files), pytest (38 tests, coverage 96 %), 13 checker
  tests, `check_docs.py`, actionlint, zizmor, `trivy fs` (both requirements files and the npm lock
  file listed, 0 findings), image build and `trivy image` gate (exit 0). CI: see the PR checks.
- Questions for the Architect: F-46 (§6).

### P-11 — Phase 2 skeleton: backend, frontend, quality gates, project Semgrep rules — 2026-12-14
- Precondition: P-10 (PR #7) was still open when the prompt arrived. The branch
  `feat/phase2-skeleton` was created from `main` at `baf19c6`; the project lead merged PR #7
  during the session and `main` was merged into the branch (ordinary merge, no force-push).
- Backend: `pyproject.toml`; `requirements/` (pip-tools, hashed, compiled on Linux / Python 3.12);
  `src/lease_rag/` with `create_app()`, typed settings (`LEASE_` prefix), JSON logging, request-ID
  and security-header middleware, generic error bodies, `Cache-Control: no-store`, CORS off by
  default, OpenAPI off by default, `/health/live` and `/health/ready`; the other packages are
  empty with a docstring. Tests in `tests/unit/` (37 tests, coverage 96 %, threshold 85 %).
- Frontend: `frontend/` (React, TypeScript, Vite): `lang="ar" dir="rtl"`, system fonts, header,
  chat placeholder, health indicator calling `/api/health/live` through the dev proxy; 5 tests.
- `Dockerfile` (multi-stage, base pinned by digest, non-root user 10001, healthcheck). No compose
  file, no database.
- `.semgrep/lease-rag.yml`: 7 project rules with tests; wired into the `sast` job.
- CI: `python-quality` active; new `frontend-quality`; `ci-summary` needs both. Dependabot for pip
  (`/requirements`) and npm (`/frontend`). Ruff pre-commit hook.
- Docs: ADR-0011 (ARCH-6 decided); architecture §6, §8, §9; `docs/devsecops/ci-cd.md`;
  `README.md`; `CLAUDE.md` phase line (authorized; 89 lines); `HANDOFF.md`.
- Dependencies: only those approved by name in P-11, plus `@types/react`, `@types/react-dom`, and
  `@testing-library/dom`, approved by the project lead during the session. Licenses in ADR-0011.
- Verification run (local): Ruff lint and format, mypy, pytest in a Python 3.12 container; ESLint,
  `tsc`, Vitest, `vite build`, `npm audit` (0 vulnerabilities); Semgrep rule tests 7/7 and a full
  scan with project and registry rules, 0 findings; Trivy and Gitleaks clean; actionlint and zizmor
  clean; the image was built and run: headers and `no-store` present, user `10001`, healthcheck
  `healthy`; the dev proxy returned the API's answer. CI: see the PR checks.
- Not done / deferred: the health indicator was not looked at in a real browser (browser tool not
  connected; covered by the unit tests and the proxy call); findings F-40 to F-45.
- Questions for the Architect: F-40 to F-45 (§6).

### P-10 — Post-merge follow-up for ADR-0010; F-36 confirmations — 2026-12-14
- Precondition: PR #5 merged as `436e2c4`, PR #6 as `baf19c6` (`main` = `baf19c6`). Branch
  `docs/post-merge-0010` from `main` → new PR (not merged). Documentation only.
- Changed: `docs/security/database-security.md` — §4 (`authz.resolve_session`; session table and
  rate-limit state table; F-36 confirmations), §5.1, §5.4, §6, §10 (job-table partial index
  confirmed; indexes for the two new tables), §14, §15 (T40–T42 from ADR-0010, T43–T45 for the new
  tables; now T1–T45), §16 (OPEN-22 row moved into numeric order);
  `docs/adr/0010-right-sized-scalability.md` (addendum; body unchanged); `docs/adr/README.md`
  (ADR-0010 row; rows 0006–0009 were present); architecture §4, §8 (Phase 7 row), §9 (ARCH-9);
  `docs/security/rbac-authorization.md` §6 and the test range; the database-security skill (test
  range only); `HANDOFF.md` §3–§6.
- New tables in the design: sessions (token hash only, short absolute and idle expiry, automatic
  purge, lookup only through `authz.resolve_session`, no direct read by the runtime role) and
  rate-limit state (`user_id`, counters, timestamps; 24-hour retention; `lease_app_rw` only;
  own-rows RLS).
- F-36 confirmed by the Architect (all points); the Part B follow-up is closed (F-37, F-38).
- Verification run: `check_docs.py` OK (23 files); T1–T45 unique and gapless; CI: see the PR checks.
- Not done / deferred: no schema or code. Phase exit rows in architecture §8 do not yet name
  T40–T45 (F-39).
- Questions for the Architect: F-39 (§6).

### P-09 Part B — ADR-0010 right-sized scalability; OPEN-22 decided — 2026-12-13
- Branch `docs/adr-0010-scalability` from `main` → PR #6, merged by the project lead as `baf19c6`.
  Documentation only.
- New file: `docs/adr/0010-right-sized-scalability.md`. Changed: `database-security.md` §16
  (OPEN-22 decided: about 20 users, worst case for concurrent users); architecture §10 (new).
- Deferred at the time, to avoid conflicts with PR #5, and closed by P-10: T-numbers for the three
  ADR-0010 tests, the ADR index row, the Phase 7 row, this file.
- Verification run: `check_docs.py` OK; trial merge with the PR #5 branch without conflicts; CI on
  PR #6: all checks passed.

### P-09 Part A — Decisions on F-31 to F-35 applied to the P-08 PR — 2026-12-13
- Branch `docs/adr-0006-0009`, same PR as P-08. Documentation only. Not merged.
- F-31 / ARCH-11 decided — **reserved `UNASSIGNED` city**: `contracts.city_id` is `NOT NULL`; an
  unassigned contract references a reserved system city, so the composite foreign key is always
  enforced and the first assignment is an ordinary move through the cascade. The reserved city can
  never be granted. Every "`city_id` `NULL`" statement was replaced.
- F-32 / ARCH-8 decided — **job-scoped service principal**: access to a contract only while an
  open, claimed ingestion job exists for it; jobs opened by sync events or by an admin through
  `authz.request_reprocess` (audited); a job survives assignment or a move.
- F-33 confirmed: no per-user upload in v1.
- F-34 decided — **fetcher / loader split**: the fetcher holds the Graph certificate, has no table
  access, and may only execute `ingest.enqueue_document`; the loader holds the database
  credentials, no Graph credential, no internet egress.
- F-35 confirmed as written; file storage location stays OPEN-8.
- Changed: ADR-0007 and ADR-0008 (addenda; bodies not rewritten); `database-security.md` §2–§6,
  §9–§11, §14, §15 (T13, T17, T25–T27, T31 reworded; T35–T39 added; now T1–T39), §17 (R22–R24);
  `rbac-authorization.md`; architecture §3, §4, §8, §9 (ARCH-8, ARCH-9, ARCH-11); four skills;
  `HANDOFF.md`.
- Verification run: `check_docs.py` OK (22 files); CI: see the PR checks.
- Questions for the Architect: F-36 (§6).

### P-08 — ADRs 0006–0009: renewals, folder sync, city-based access, extraction pipeline — 2026-12-13
- Precondition: PR #4 merged (`main` = `f6c1e05`). Branch `docs/adr-0006-0009` from `main` → new
  PR (not merged). Documentation only: no code, dependency, workflow, or spike change.
- New files: `docs/adr/0006-contract-lifecycle-renewals.md`,
  `docs/adr/0007-folder-sync-microsoft-graph.md`, `docs/adr/0008-city-based-access.md`,
  `docs/adr/0009-text-extraction-and-ocr-pipeline.md`.
- Changed: `docs/adr/README.md` (index), ADR-0001 and ADR-0002 (addendum lines; ADR-0002 status
  "Superseded in part by ADR-0008"); `docs/security/database-security.md` §1, §3–§6, §9–§11,
  §14–§17; `docs/security/rbac-authorization.md`; architecture §1–§5, §7–§9; the
  database-security, db-indexing, idor-prevention, and rbac-authorization skills; `CLAUDE.md`
  rules 1–2 (explicitly authorized; 89 lines); `HANDOFF.md`.
- What changed in the design: department → city everywhere in the access model, with
  `user_cities` (many-to-many) and a nullable `contracts.city_id` (unassigned); city suggestion
  plus admin confirmation; folder sync with a service principal instead of per-user upload;
  renewal chain; text source and unverified flag in lineage; tests T24–T34 added (T1–T34, gapless);
  OPEN-17 to OPEN-21 and ARCH-11 opened; ARCH-1 decided, ARCH-8 partly decided; risks R19–R22
  added, R15 raised to High.
- Verification run: `check_docs.py` OK (22 files); `CLAUDE.md` 89 lines; a search for
  "department" in `docs`, `.claude`, and `CLAUDE.md` leaves only superseded or historical mentions
  and the name of the business unit ("rent department"); CI: see the PR checks.
- Not done / deferred: no schema or code (Phase 3 and later); OPEN-17 to OPEN-21, ARCH-8 (rest),
  ARCH-11.
- Questions for the Architect: F-31 to F-35 (§6).

### P-07d — City-assignment decision recorded on PR #4 — 2026-12-13
- Branch: `chore/spike-city-extraction`, same PR #4. Documentation only. Not merged.
- Changed: report section 15 (status line and 15.6, now "Decision (2026-12-13)"; measured numbers
  and limitations unchanged); `HANDOFF.md`.
- Decision (project lead + Architect, 2026-12-13): version 1 assigns a city by suggestion plus
  admin confirmation — every new contract starts unassigned, the system shows the M5 suggestion
  if any, an admin confirms or corrects it; a bulk-confirmation screen is planned for the initial
  import. Automatic assignment is built but disabled by default; it may be enabled only after
  measured precision of at least 99 % on at least 100 contracts with a known property city
  (labelled set outside the repository), and only under the three-signal rule (single
  label-anchored city, matching independent signal, text-layer source). No labels exist for the
  current sample, so it stays disabled until a labelled set or approved LLM-based field
  extraction (OPEN-7) exists.
- Verification run: `check_docs.py` OK; CI: see the PR checks.
- Not done / deferred: the ADR and the open-decision entry for this decision do not exist yet and
  are described in words only (P-08).
- Findings: F-27 mitigated by decision; F-24 superseded (§6).

### P-07c — Spike: label-anchored property-city extraction — 2026-12-13
- Context given by the prompt: PR #3 merged (`main` = `e5a8164`); the Architect decided the open
  part of ARCH-1 — hybrid: repaired pdfminer.six text (repair v2) as primary, Tesseract fast OCR
  only for pages failing the classification rule or the reading-order gate, OCR-read numbers
  "unverified", hyphen-joined numbers in the order on which repair v1 and pypdfium2 agree. The
  ADR for this is left to P-08.
- Branch: `chore/spike-city-extraction` from `main` → new PR (not merged).
- New files in `spikes/pdf_extraction/`: `city_extract.py`, `run_city.py`, `tests/test_city.py`.
  Changed: `cities.py` (returns city sets for in-process comparison), `README.md`; report
  section 15; `HANDOFF.md`. No new dependency; Dockerfile and `requirements.txt` unchanged.
- Sample unchanged: 11 PDFs, 6.29 MB, 99 pages (88 from the text layer, 11 from OCR).
- Result in one line: label-anchored extraction gives exactly one city for 7 of 11 contracts and
  never two, but none of the hits lies inside a detected property section, and where it can be
  compared with the only city named inside the property sections the two differ in 2 of 4
  contracts (F-27); section detection by heading words does not work on these layouts (F-28);
  the sample is one layout family, so "mixed layouts" stays unmeasured (F-29). Proposed: no
  automatic city assignment yet; the extracted city is a suggestion for the admin queue —
  [report section 15](docs/spikes/2026-12-pdf-extraction.md#15-p-07c-label-anchored-property-city-extraction).
- Verification run: 93 spike unit tests OK in the container; four runs on the sample, 0 errors
  each (runs 2 to 4 added counts-only diagnostics; method results identical); `check_docs.py`
  OK; Trivy and Semgrep with the CI flags run locally; CI: see the PR checks.
- Data rules: Claude Code read only `summary_c.json` and the run log. No file in the sample
  folder or under the work folder's text, image, or signature files was opened or listed.
- Not done / deferred: the ADR for ARCH-1 (P-08); ground-truth property cities; contracts in
  other layouts. Nothing was deleted.
- Questions for the Architect: F-27 to F-30; F-24 updated (§6).

### P-07b — Spike follow-up: repair the text layer or OCR every page — 2026-12-13
- Branch: `chore/spike-pdf-extraction`, same PR #3. Not merged.
- New files in `spikes/pdf_extraction/`: `order.py` (reading-order repair v2 + gate),
  `fidelity.py` (numeric-token comparison), `cities.py` (city list as escaped code points),
  `run_followup.py`, `diagnose_numbers.py`, `tests/test_followup.py`. Changed: `Dockerfile`
  (adds the `tessdata_best` Arabic model, tag 4.1.0, pinned by SHA-256), `metrics.py` (p25/p75),
  `README.md`; report section 14; `HANDOFF.md`. `requirements.txt` unchanged.
- Tool decisions: `python-bidi` not used — LGPL v3; in-house `order.py` instead.
- Sample unchanged: 11 PDFs, 6.29 MB, 99 pages (88 text-layer, 11 need OCR). 726 OCR jobs
  (two models; four degradation levels on text pages), 0 errors.
- Result in one line: repaired text passes the reading-order gate on 88 of 88 pages; text layer
  and OCR give the same numbers on 0 of 88 pages, and OCR misses about 30 % of amount-like and
  10 % of date-like tokens (F-22); the best model does not help; the part order of hyphen-joined
  numbers in the repaired text is undetermined (F-23); city mentions identify one city in only
  3 to 5 of 11 contracts (F-24). Proposed: hybrid with the text layer as primary source, OCR
  only as fallback — [report section 14](docs/spikes/2026-12-pdf-extraction.md#14-p-07b-follow-up-repair-the-text-layer-or-ocr-every-page).
- Verification run: 76 spike unit tests OK in the container; follow-up run and number diagnostic
  on the sample, 0 errors; `check_docs.py` OK; Trivy and Semgrep with the CI flags run locally;
  CI on PR #3: see the PR checks.
- Data rules: Claude Code read only `summary_b.json`, `summary_b_numbers.json`, and the run log.
  No file in the sample folder or under the work folder's text and image folders was opened or
  listed. City names exist only as escaped code points in `cities.py`; summaries hold counts.
- Not done / deferred: decision on the open part of ARCH-1 (Architect); human-transcribed pages;
  a bidirectional-text library; architecture §4 normalization list (outside this prompt's scope).
  Nothing was deleted.
- Questions for the Architect: F-22 to F-26; F-16 to F-21 updated (§6).

### P-07 — Phase 1 spike: Arabic PDF extraction and OCR measurement — 2026-12-13
- Branch: `chore/spike-pdf-extraction` from `main` (`cd1059e`; PR #1 was already merged) → PR #3,
  https://github.com/moyassin273101-svg/lease-rag/pull/3. Not merged.
- New files: `spikes/pdf_extraction/` (`run_spike.py`, `normalize.py`, `classify.py`, `metrics.py`,
  `guard.py`, `tests/test_spike.py`, `Dockerfile`, `requirements.in`, `requirements.txt`,
  `README.md`); `docs/spikes/2026-12-pdf-extraction.md`. Changed: architecture §9 ARCH-1 row
  (link to the report; evidence available, decision pending); `HANDOFF.md`.
- Sample: 11 PDFs, 6.29 MB, 99 pages, read from a folder outside the repository through a
  read-only mount, in a container with `--network none`, read-only root, all capabilities dropped.
  Per-page output stayed in a work folder outside the repository and outside OneDrive.
- Result in one line: 88 text-layer pages, 11 pages need OCR; neither pypdfium2 nor pdfminer.six
  returns the Arabic text layer in reading order (F-16); local Tesseract looks usable by proxy
  measures but is not proven (F-17). Numbers and the proposed ARCH-1 recommendation:
  [spike report](docs/spikes/2026-12-pdf-extraction.md).
- Verification run: 41 spike unit tests OK in the container; the spike ran 4 times on the sample
  (0 errors each; runs 1–2 had method flaws described in the report §2; runs 3 and 4 gave
  identical results apart from timing); `check_docs.py` OK (18 files); CI unit tests 13/13;
  Trivy and Semgrep with the CI flags, run locally: no findings. After the run: `git status` showed
  only the new spike and report files; no document hash and no Arabic text other than the two
  allow-listed keywords under `spikes/`.
- Data rules: Claude Code read only `summary.json` and the run log. It did not open, list, or
  print any file in the sample folder, nor the text, image, CSV, or lexicon files in the work folder.
- Not done / deferred: ARCH-1 decision (Architect); human-transcribed evaluation pages; hosted OCR
  (blocked by OPEN-7); a real bidirectional-text library (needs approval by name). The work folder
  and the local Docker image were left in place; nothing was deleted.
- Questions for the Architect: F-16 to F-21 (§6).

### P-06 — Merge PR #2, update PR #1, close F-13/F-14 — 2026-12-13
- PR #2: already merged when this session started (09:52:29Z, by the project lead's account) as a
  merge commit `94a0069` (parents `7534755`, `da2be2d`; GitHub's default subject). Claude Code did
  not run `gh pr merge`; no `--admin`; remote branch kept. `main` CI run 49095059277: 7/7 green;
  CodeQL and Dependabot Updates runs green.
- PR #1: `git merge --no-ff origin/main` → `9e74bc7`, no conflicts. Local: unit tests 13/13 OK,
  `check_docs.py` OK (17 files).
- Changed files: `docs/architecture/architecture-and-build-plan.md` §7 (synthetic-only test data,
  D-20), §8 Phase 2 link (D-19); `docs/devsecops/ci-cd.md` §5 and §7 ADR-0005 links (D-19), §6 Cost
  (D-21); `HANDOFF.md`.
- Verification run: PR #1 CI run 49095242870 on `bf534c0`: 7/7 pass + CodeQL + Dependabot config
  check; merge state `CLEAN`.
- Not done / deferred: PR #1 not merged (Architect's final review).
- Questions for the Architect: none new (see report).

### P-05 addendum — GitHub settings recorded as applied — 2026-12-13
- Branches: `docs/phase1-decisions` (ADR-0005 addendum, R18 wording, HANDOFF) and
  `chore/ci-pipeline` (`docs/devsecops/ci-cd.md` §5, §7, new §9).
- Verification run: read-only `gh api` on security_and_analysis, private-vulnerability-reporting,
  vulnerability-alerts, automated-security-fixes, dependency-graph/sbom, code-scanning/default-setup,
  actions/permissions (+ selected-actions, workflow, fork-pr-contributor-approval),
  branches/main/protection, immutable-releases → all as stated in the addendum. Malware alerts:
  no read API, not verified. CodeQL: configured, `languages: []`.
- Commits: PR #1 `76cf070` (ADR-0005 addendum, R18) + this HANDOFF commit; PR #2 `da2be2d`.
- CI on PR #2 run 49094501230 (`da2be2d`): 7/7 pass; merge state `CLEAN` under the new branch protection.
- F-12 and F-15 resolved.

### P-05 — Public-repository safeguards; F-09/F-10/F-11 closed — 2026-12-13
- Branches: `docs/phase1-decisions` (PR #1) and `chore/ci-pipeline` (PR #2). No workflow logic changed.
- PR #1 changed files: `CLAUDE.md` (Dependabot branch exception D-12; rule 15 D-13);
  `.claude/skills/git-workflow/SKILL.md` (D-12); new `docs/adr/0005-public-repository.md` and the
  ADR index (D-14); `docs/security/database-security.md` §17 R18 (D-14);
  `docs/architecture/architecture-and-build-plan.md` §8 Phase 1, 2, 3 rows (D-15); `HANDOFF.md`.
- PR #2 changed files: `docs/devsecops/ci-cd.md` (F-10 decision, §5 branch protection, new §7
  Public repository, new §8 Maintenance) (D-17); new `SECURITY.md` (D-18).
- Verification run: `check_docs.py` OK on both trees (PR #1 tree via a temporary worktree);
  unit tests 13/13 OK; `wc -l CLAUDE.md` → 89; PR #2 CI run 49093829341: 7/7 pass.
- GitHub settings read (read-only `gh api`, nothing changed): private vulnerability reporting
  enabled; secret scanning and push protection disabled; `main` not protected, no rulesets;
  fork-PR approval `first_time_contributors` (F-12).
- Not done / deferred: GitHub settings (project lead); link to `docs/devsecops/ci-cd.md` after PR #2 merges (F-13).
- Questions for the Architect: F-12, F-13, F-14, F-15 (§6).

### P-04 — F-06/F-07/F-08 resolutions (PR #1) + CI pipeline and CD design (PR #2) — 2026-12-13
- Branches: Part 1 on `docs/phase1-decisions` (PR #1); Part 2 on `chore/ci-pipeline` from
  `origin/main` (PR #2, https://github.com/moyassin273101-svg/lease-rag/pull/2). No file overlap.
- Part 1 changed files: `docs/security/rbac-authorization.md` (§3, §5, §6 `authz.move_contract`,
  §7 reordered flow + Login / `authz.resolve_login`, §13, §14); `docs/security/database-security.md`
  (§4 `authz` functions, §5.3 order + login, §5.4 move bullet, §15 T21 + new T23);
  `docs/adr/0002` (addendum); `CLAUDE.md` ("Until Phase 3" sentence, D-10); skills
  rbac-authorization (request order, login, moves), database-security (T1–T23).
- Part 2 new files: `.github/workflows/ci.yml`, `.gitleaks.toml`, `scripts/ci/check_docs.py`,
  `tests/ci/test_check_docs.py`, `.github/dependabot.yml`, `.pre-commit-config.yaml`,
  `docs/devsecops/ci-cd.md`.
- Verification run: docs-check unit tests 13/13 OK (Python 3.11, 3.14); `check_docs.py` OK on
  `main`+CI tree and on the PR #1 tree; link check 0 broken; T1–T23 gapless; `wc -l CLAUDE.md` → 83.
  Via official Docker images: actionlint clean, zizmor no findings, Gitleaks no leaks (full
  history), Trivy exit 0, Semgrep 0 findings.
- CI on GitHub (run 49092300743): **all 7 jobs not started** — "recent account payments have
  failed or your spending limit needs to be increased". Not a check failure; no code change made.
- Not done / deferred: green CI on GitHub (needs billing fix, F-09); `pre-commit install` not run
  (per prompt); architecture §8 not linked to `docs/devsecops/ci-cd.md` (Architect to wire).
- Questions for the Architect: F-09, F-10, F-11 (§6).

### P-03 — Baseline commits, GitHub connection, Phase-1 business decisions — 2026-12-13
- Branch: baseline commits on `docs/database-security` (`070d5ac`, `7534755`); `main` bootstrapped
  from it and pushed; Part B on `docs/phase1-decisions`. Remote `origin` added (private repo,
  `git ls-remote` showed no refs before the first push).
- Changed files: new `docs/adr/0001`–`0004`, `docs/adr/README.md` (index);
  `docs/security/database-security.md` (header, §1, §3 rewritten, §4, §5.1, §5.2, §5.4, §6, §9,
  §10, §11, §14, §15 T5–T7, T13, T16, T17 + new T18–T22, §16 status column + OPEN-16, §17 R1, R4,
  R12, R14 + new R15–R17); `docs/security/rbac-authorization.md` (rewritten for ADR-0002);
  `docs/architecture/architecture-and-build-plan.md` (§1, §3 diagram/text, §4 A0/A1/A2 + scratch +
  page-count check + job INSERT rule, §5 hosted models, §6, §7, §8 phases, §9 ARCH-1/2/4/8/9/10);
  `CLAUDE.md` (phase, rules 1–3 per B5); skills rbac-authorization, idor-prevention,
  database-security, db-indexing; `HANDOFF.md` §2–§6.
- Verification run: see P-03 report (wc, link check, ID/ADR/T checks, greps, git state).
- Not done / deferred: nothing implemented; all design text. Phase-1 spike not started.
- Questions for the Architect: F-06, F-07, F-08 (§6).

### P-02 — Apply Architect decisions on P-01 findings — 2026-12-13
- Branch: `docs/database-security` (no commits; no remote; files unchanged since P-01 before this session).
- Changed files:
  - `docs/architecture/architecture-and-build-plan.md`: §3 diagram + component row (two-stage
    ingestion), §4 rewritten (Stage A parse / Stage B load, job table rules) (D-1); §8 Phase 2
    notebook rule (D-7), Phase 4 exit adds T16/T17; §9 ARCH-1 note, new ARCH-10.
  - `docs/security/database-security.md`: §4 `lease_app_rw`, `lease_ingest_rw`, `lease_ingest`
    rows + `contract_access` read rule (D-1, D-2, D-3; superseded by ADR-0002 in P-03); §5.2
    per-role policies (D-2); §5.4 `contract_access` SELECT policy (superseded by ADR-0002) + measured fallback note (D-3); §15 T2, T3, T13 extended,
    T16, T17 added (D-1, D-2, D-4); §17 R14 (D-1).
  - `docs/security/rbac-authorization.md` §8 (D-3, wording); `.claude/skills/database-security/SKILL.md`
    (D-1, D-2, D-3, T1–T17); `CLAUDE.md` branch prefixes (D-5); `.gitignore` `*.ipynb` (D-7);
    `HANDOFF.md` §3, §4 (D-6), §5, §6.
- Verification run: `wc -l CLAUDE.md` → 82; link check over docs/, CLAUDE.md, HANDOFF.md,
  .claude/skills/ → 20 links, 0 broken; every OPEN/ARCH ID used is defined exactly once;
  T1–T17 each defined once, no gaps; `TO lease_app_rw` → 2 hits, both illustrative policies
  annotated per D-2; `git check-ignore -v` matches `test.ipynb`, `a.PDF`, `.env`; `.env.example`
  not matched.
- Not done / deferred: no commit (not authorized). Nothing implemented; all changes are design text.
- Questions for the Architect: ARCH-10 (trusted page count, scratch location/cleanup); F-05.

### P-01 — Review and integrate architecture + handoff docs — 2026-12-13
- Branch: `docs/database-security` (no commits; all files untracked).
- Found already present before this session (files saved 11:02–11:03): `lease_ingest` / `lease_ingest_rw`
  rows in database-security.md §4, `docs/adr/README.md` with template, CLAUDE.md pointers to
  HANDOFF.md and the architecture doc. Reviewed, kept.
- Changed files: `docs/security/database-security.md` (§2 role count and separation-of-duties
  wording, §4 `lease_ingest_rw` row uses exact table names), `docs/architecture/architecture-and-build-plan.md`
  (§3 tag, §9 new ARCH-9 for the job table), `.gitignore` (case-insensitive PDF pattern,
  `.ipynb_checkpoints/`), `HANDOFF.md` (§3, §5, §6).
- Verification run: `wc -l CLAUDE.md` → 82; link check over docs/, CLAUDE.md, HANDOFF.md → all
  targets and anchors exist; `[OPEN-n]`/`[ARCH-n]` grep → every ID defined; `git check-ignore`
  on sample paths → .env*, PDFs (incl. `.PDF`), data/contracts dirs, dumps, venvs, caches ignored,
  `.env.example` not ignored.
- Not done / deferred: no commit (not authorized). F-01–F-04 reported, not fixed in the security docs.
- Questions for the Architect: see §6 and the P-01 report.

## 6. Open findings

| ID | Severity | Finding | Status |
|---|---|---|---|
| F-01 | Medium | `lease_ingest` parses untrusted PDFs (OCR, text extraction) in a process that holds DB credentials and may set `app.user_id` to any submitting user. A parser exploit there acts as any user with a job (database-security.md §5.6 limit applies). Proposed: parse in a sandboxed step without DB credentials; the job's user comes only from the job row written by the API from the session | Mitigated in design (P-02; Stage A split into A0/A1/A2 in P-03, ADR-0004); verify in Phase 4 with T16/T17/T22 |
| F-02 | Low | database-security.md §5.2 and the database-security skill say policies are `TO lease_app_rw`; the `lease_ingest_rw` row says policies also name the ingestion role. Needs one consistent statement if the role is adopted | Resolved in design (P-02, D-2); verify in Phase 3 with T3 |
| F-03 | Low | Neither group role is listed with `SELECT` on `contract_access`, which every RLS predicate subquery reads with the invoker's rights (and `contract_access` is itself RLS-protected). Grants and a matching policy must be specified | Superseded by ADR-0002 |
| F-04 | Info | Tests T2 and T13 (database-security.md §15) name only `lease_app` / `lease_readonly`; they should cover `lease_ingest` if adopted | Resolved in docs (P-02, D-4); tests not yet implemented |
| F-05 | Low | Stage B must check "page count equals the PDF's page count", but every way to get that count outside Stage A parses the untrusted PDF again, outside the sandbox. Source not specified. Tracked as ARCH-10 | Resolved in design (P-03, ADR-0004); verify in Phase 4 |
| F-06 | Low | rbac-authorization.md §7 loads permissions (step 2) before setting `app.user_id` (step 4), but `user_roles` and now `users` are RLS-protected to own rows for the group roles, so step 2 returns nothing outside a context-set transaction. Login also needs to find a user by `external_subject` before the user ID is known. Needs a defined path (authz function or reorder) | Resolved in design (P-04: reordered flow, `authz.resolve_login`, T23); verify in Phase 3 |
| F-07 | Low | CLAUDE.md "Before starting database or infrastructure work" still says "During initialization, do not start a PostgreSQL server…". The phase is now Phase 1, so the sentence can be read as no longer applying. Not changed (outside the B5 authorization) | Resolved (P-04) |
| F-08 | Info | Design interpretation to confirm: `contract:read_all` widens `SELECT` policies only (write policies use the department branch), and contracts are created in the uploader's department (B4 WITH CHECK). Example permission `contract:change_department` introduced for moves; holders per OPEN-15 | Confirmed (P-04); moves only via `authz.move_contract` (ADR-0002 addendum, T21) |
| F-09 | Medium | GitHub Actions jobs are not started on this account ("recent account payments have failed or your spending limit needs to be increased"). Until fixed, no CI check runs on any PR, so `ci-summary` cannot gate merges | Resolved (2026-12-13): repository made public; CI verified green on PR #2 by the Architect |
| F-10 | Low | Semgrep registry rulesets (`p/python`, `p/secrets`, `p/github-actions`) are under the Semgrep Rules License v1.0, not an OSI license (engine is LGPL-2.1). Needs confirmation that internal CI use is acceptable; they are also pinned by name only (content not versioned) | Accepted (P-05): Semgrep Rules License v1.0 acceptable for internal scanning of our own code; registry drift accepted; project-specific local rules planned for Phase 2 |
| F-11 | Info | Dependabot creates `dependabot/…` branches, outside the CLAUDE.md branch-prefix list; and CLI versions/checksums, the Semgrep digest, and pre-commit revisions need manual updates (`docs/devsecops/ci-cd.md` §3). Architecture §8 Phase 3 exit lists T18–T21 but not the new T23 | Resolved (P-05) |
| F-12 | Medium | ADR-0005 relies on four GitHub settings. Read-only check on 2026-12-13 (`gh api`): private vulnerability reporting **enabled**; secret scanning and push protection **disabled**; `main` **not protected** (no branch protection, no rulesets); fork-PR workflow approval `first_time_contributors` (ADR-0005 implies approval for outside contributors — confirm the intended level). Until fixed, `ci-summary` does not gate merges and pushes are not secret-scanned by GitHub (Gitleaks in CI still runs) | Resolved (2026-12-13): settings applied by the Architect and verified read-only by Claude Code (ADR-0005 addendum); malware alerts not verifiable by API |
| F-13 | Info | Architecture §8 Phase 2 names `docs/devsecops/ci-cd.md` as code text, and `ci-cd.md` names `docs/adr/0005-public-repository.md` as code text, because each file is on the other PR. Convert both to Markdown links after both PRs merge | Resolved (P-06) |
| F-14 | Low | Architecture §7 says "Test data: synthetic or anonymized contracts in the repository". Rule 15 and ADR-0005 allow synthetic only; "anonymized" real contracts in a public repository can be re-identified. Not changed (outside D-12..D-18) | Resolved (P-06) |
| F-15 | Low | ci-cd.md §5 asks for "at least one approval" on `main`. If the project lead is the only maintainer and also opens the PRs (as now, same GitHub account), GitHub does not let an author approve their own PR, so merges would need a bypass. Decide reviewer setup before enabling | Resolved (2026-12-13): branch protection requires a PR with 0 approvals (single maintainer); `ci-summary` required |
| F-16 | High | Phase 1 spike: on the sample, neither text extractor returns the Arabic text layer in reading order. pdfminer.six is in visual order on every text page (and returns presentation forms); pypdfium2 mixes logical and reversed runs on the same page. Text-layer pages indexed as extracted would break search, clause-aware chunking (one clause keyword was found 0 times in pypdfium2 text, 126 times after repair), and field extraction. Architecture §4 step 6 does not list visual-order repair. A simple repair of pdfminer.six text worked for measurement; production needs a real bidirectional-text implementation (library not yet approved) and a reading-order gate | Open, monitored. Recorded in [ADR-0009](docs/adr/0009-text-extraction-and-ocr-pipeline.md): the repair stays an approximation; the per-page reading-order gate sends a failing page to OCR |
| F-17 | Medium | The spike cannot state OCR accuracy. The only reference is the PDF text layer after an approximate repair; CER/WER against it are dominated by line-order differences. No page was transcribed by a person, and field-level accuracy (dates, amounts, names, ID numbers) was not measured. A small human-transcribed set, kept outside the repository, is needed before choosing between local and hosted OCR (relates to ARCH-5) | Open. P-07b measured OCR against the repaired text on all 88 text pages and compared numbers (F-22), still without a human transcription |
| F-18 | Medium | The sample is 11 contracts (99 pages); one contract supplies 10 of the 11 scanned pages, and how the files were chosen is not recorded. The text / scanned shares and the scanned-page results must not be projected onto the ~1,000 contracts. A larger, deliberately chosen sample is needed | Open. Sample unchanged in P-07b |
| F-19 | Low | The sample folder is inside a OneDrive-synced directory, so these contracts are already stored with a cloud provider. This spike sent nothing anywhere (container without network), but the fact is relevant to OPEN-7 and to where sample contracts should be kept | Open — project lead |
| F-20 | Info | Confidential spike output (per-page text, page images, lexicon, per-page CSV, including leftovers from the earlier runs) remains in the work folder outside the repository; Claude Code deleted nothing. It should be deleted by the project lead when no longer needed (same reasoning as the ADR-0004 scratch rule). A local Docker image `lease-spike:p07` also remains | Open — project lead. P-07b added a `b/` folder and two aggregate summaries to the work folder, and a local image `lease-spike:p07b`; P-07c added a `c/` folder (text, images, layout signatures), `summary_c.json`, and a local image `lease-spike:p07c` |
| F-21 | Info | Only Debian's `tessdata_fast` Arabic model (4.1.0) was measured; `tessdata_best`, image preprocessing, and other OCR engines were not approved for this spike. Persian letter and digit code points occur in 8 of 10 text-layer contracts and are missing from the normalization list in architecture §4 step 6. Image coverage did not identify scanned pages (at most 3.5 % on pages that need OCR) | Resolved in design (P-08): Persian yeh, keheh, and digits added to architecture §4 step 6; fast model chosen (ADR-0009). Preprocessing and other engines remain untried |
| F-22 | High | P-07b: local Tesseract does not reproduce the numbers of the text layer. On 88 text-layer pages rendered at 300 dpi, text layer and OCR give the same set of numeric tokens on 0 pages; OCR (fast model) misses about 30 % of amount-like and 10 % of date-like tokens, and half of the 1- and 2-digit numbers; the best model is worse. Consequences: "OCR every page" would damage numbers on pages that have a good text layer; and for scanned pages, where OCR is the only source, rent amounts, dates, and ID numbers read by OCR cannot be trusted without a separate control. Measured against a proxy reference (F-17) | Recorded in [ADR-0009](docs/adr/0009-text-extraction-and-ocr-pipeline.md): text layer first, OCR numbers flagged unverified (risk R21, test T32). Field-level OCR accuracy stays open |
| F-23 | Medium | P-07b: the part order of hyphen-joined numbers (N-M against M-N) differs between repair v2 and repair v1 / pypdfium2 for 155 tokens on 10 pages; OCR settles only a few of them, in both directions. All other number classes agree in the three text-layer readings. Needs a bidirectional-text implementation with a permissive license (to be approved by name) or a person comparing a few pages locally | Recorded in [ADR-0009](docs/adr/0009-text-extraction-and-ocr-pipeline.md): hyphen-joined numbers follow the order on which repair v1 and pypdfium2 agree |
| F-24 | Medium | P-07b: every sample contract names at least one city from a 65-city list, but only 3 to 5 of 11 name exactly one, with or without a window near property cue words. City mentions alone cannot give the property's city. The P-07b prompt refers to an ADR (number 0008) and an open decision (number 21) for this; neither exists in the repository yet, so the report does not link them | Superseded by [ADR-0008](docs/adr/0008-city-based-access.md): suggestion + admin confirmation |
| F-25 | Low | The `tessdata_best` model is downloaded from GitHub when the spike image is built. Upstream publishes no checksum, so the SHA-256 pinned in the Dockerfile records the first download (trust on first use; same bytes at tag 4.1.0 and on the default branch). The "best" runs pair it with Debian's fast English model. Acceptable for a spike; a production image needs a vetted model source | Open |
| F-26 | Info | P-07b timing was taken with 12 parallel workers on a laptop and is about twice the per-page time of the P-07 run; the 17 / 35 CPU-hour projection for 1,000 contracts is an order of magnitude. The city list leaves out names that are also common words, so city counts are a lower bound | Open — information |
| F-27 | High | P-07c: the city found by label-anchored extraction is not shown to be the property's city. No label hit lies inside a detected property section; every hit sits under another section's heading; and in 2 of the 4 contracts where it can be compared with the only city named inside the property sections, the two cities differ. Automatic assignment from this signal could attach a contract to the wrong city. High if the city drives who may see a contract; no extracted city was checked by a person | Mitigated by [ADR-0008](docs/adr/0008-city-based-access.md): no automatic assignment in v1; enabling it needs the criteria in that ADR (OPEN-21) |
| F-28 | Medium | P-07c: finding the property section by heading words does not work on the sample. The heading phrases occur 146 times in 11 contracts (60 with a stricter rule), median section 15 lines, so they are clause wording, not form headings. The vocabulary was written without reading the contracts (data rules). A structural anchor has to be designed with the project lead looking at real layouts locally | Open |
| F-29 | Medium | P-07c: the sample does not contain mixed layouts. By known headings and labels the 11 contracts form one family (6 identical-signature groups of 4, 2, 2, 1, 1, 1 that all merge at 75 % similarity). The project lead's "mixed formats" cannot be measured until contracts in other formats are added to the sample (extends F-18) | Open — project lead |
| F-30 | Low | P-07c: 4 of 11 contracts have no recognized city label followed by a listed city, and 1 of the 7 single-city results rests on OCR text only. With the lower-bound city list, a property outside the list yields "no city" or only another party's city | Open |
| F-31 | Medium | P-08: ADR-0008 keeps the composite foreign key `(contract_id, city_id)` with `ON UPDATE CASCADE` and also lets `contracts.city_id` be `NULL` while unassigned. A composite foreign key is not enforced and does not cascade while a column is `NULL`, so derived rows would not follow the first assignment by themselves. Recorded as ARCH-11 with two options (the assignment function updates derived rows in the same transaction, or a reserved "unassigned" city row instead of `NULL`); no option was chosen | Resolved in design (P-09): reserved `UNASSIGNED` system city, `city_id` `NOT NULL` — ADR-0008 addendum; ARCH-11 decided; test T35 |
| F-32 | Medium | P-08: the service principal's RLS branch covers only unassigned rows (as decided). Four cases are therefore undefined and recorded under ARCH-8: re-processing a contract that already has a city (re-OCR, re-embed), sync events on a contract that already has a city (new document version, rename, `source_missing` flag), a job still running when an admin assigns the city, and an admin-requested re-run through the API | Resolved in design (P-09): job-scoped service principal and `authz.request_reprocess` — ADR-0007 addendum; ARCH-8 decided; tests T31, T36, T37 |
| F-33 | Low | P-08 interpretation to confirm: with folder sync as the v1 source, per-user upload through the API is treated as not part of v1. `contract:upload` was removed from the example permissions; `lease_app_rw` gets no `INSERT` on `contracts` or the job table; `lease_ingest_rw` gets it instead; ARCH-9 was reworded. If manual upload is wanted in v1, these lines change | Confirmed (P-09): no per-user upload in v1 — ADR-0007 addendum |
| F-34 | Low | P-08: in ADR-0007 the sync process holds both the Graph credential (network egress to Microsoft) and the ingestion database credential. Splitting it into a fetcher without database access and a loader without network would match the Stage A / Stage B separation; not decided | Resolved in design (P-09): fetcher / loader split, `ingest.enqueue_document` — ADR-0007 addendum; risk R23; tests T38, T39 |
| F-35 | Info | P-08 choices made while applying the decisions, to confirm: unassigned contracts are visible to `contract:assign_city` holders through a `SELECT`-only RLS branch; the fetched file is kept in the system's own store (OPEN-8) because the source may delete it; pdfminer.six joins A1 as a third PDF library; permission and function names (`contract:assign_city`, `contract:change_city`, `user:manage_cities`, `contract:link_renewal`, `contract:ingest`, `authz.assign_contract_city`, `authz.grant_city`, `authz.revoke_city`, `authz.link_renewal`) are examples; a `get_contract_history` tool and an `include_history` argument were added to the tool table; risk R15 was raised from Medium to High; Phase 3 and Phase 4 entry conditions now list OPEN-20, ARCH-11 and OPEN-17 to OPEN-19, ARCH-8 | Confirmed as written (P-09); file storage location stays OPEN-8 |
| F-36 | Info | P-09 Part A points written while applying the decisions, to confirm: (1) a job's `submitted_by` now only records who asked (service principal for sync events, the admin for a re-run); the loader always acts as the service principal and its access comes from the job-scoped branch. (2) `authz.move_contract` and `authz.assign_contract_city` reject a system city as target, so there is no path that puts a contract back into `UNASSIGNED`. (3) The job-scoped RLS predicate is correlated with the protected row (unlike the city predicate); it needs a partial index on the job table and an `EXPLAIN` check in Phase 3. (4) Whether "claimed by the worker" must name the specific worker, and the set of open statuses, are left to Phase 3 under ARCH-9. (5) ADR-0007 and ADR-0008 keep their original sentences; the addenda state which ones they replace | Confirmed (P-10), all points: (1) `submitted_by` records the requester only; (2) no path back to `UNASSIGNED`, a wrong assignment is corrected with `authz.move_contract`; (3) partial index on open jobs by `contract_id`, verified with `EXPLAIN` in Phase 3 (database-security §10); (4) worker identity and the open-status set decided in Phase 3 under ARCH-9 |
| F-37 | Low | P-09 Part B left a follow-up for after the merge of PR #5: T-numbers for the three ADR-0010 tests, the ADR index row, the Phase 7 row, HANDOFF, and the position of the OPEN-22 row | Closed (P-10) |
| F-38 | Info | ADR-0010 puts sessions and rate-limiter state in PostgreSQL; the security documents did not list these tables, their grants, or their retention | Resolved in design (P-10): database-security §4, §5.1, §6, §10; tests T43–T45; verify in Phase 3 |
| F-39 | Info | P-10 points written while specifying the two new tables, to confirm or decide: (1) the function name `authz.resolve_session` is an example; the runtime role has no direct `SELECT` on the session table, so creating a session at login and ending it at logout also need `authz` functions, which are not named yet. (2) The absolute and idle expiry values are left to configuration; no numbers were chosen (related to OPEN-14). (3) "Purged automatically" does not yet say which process runs the purge and under which role; with own-rows RLS on the rate-limit table a purge across users needs its own narrowly scoped function. (4) Failed-login counting happens before the user ID is known, so it cannot use the own-rows policy of the rate-limit table as written; it probably belongs inside the `authz` login path, keyed without storing the subject in plain text. (5) T40–T45 are not yet named in any phase exit row of architecture §8 (the prompt changed only the Phase 7 content cell). (6) The test range in the database-security skill and in rbac-authorization.md was updated to T1–T45, outside the files the prompt listed | Open — confirm |
| F-40 | Medium | P-11: Trivy recognizes Python lock files only under the name `requirements.txt`, so `requirements/runtime.txt` and `requirements/dev.txt` are **not** in the `vuln-scan` job (the npm lock file and both Dockerfiles are). Tested fix, not applied because P-11 authorized no change to that job: add `--file-patterns "pip:requirements/.*\.txt$"` to the Trivy command (local run: both files scanned, 0 HIGH or CRITICAL). Until then GitHub's Dependabot alerts are the only automatic control for Python packages | Resolved (P-11b): `--file-patterns` added to `vuln-scan`; the CI log lists both requirements files and the npm lock file as scanned targets |
| F-41 | Low | P-11: `scripts/ci/` and `tests/ci/` do not pass the new Ruff checks (line length, format, `print`), and P-11 did not allow changing them. They are excluded in `pyproject.toml` with a comment; their own unit tests still run in `docs-check` | Resolved (P-11b): exclusion removed; both files pass Ruff and strict mypy; 13 checker tests pass; `check_docs.py` output unchanged |
| F-42 | Low | P-11: `starlette.testclient` warns that using it with httpx is deprecated and names another client library, which is not approved. The warning is filtered in `pyproject.toml`; a later Starlette release may remove httpx support, which would need an approved replacement | Open — watching (no action until a Starlette release requires it) |
| F-43 | Low | P-11: the API image is not built or scanned in CI, and the base image digest in the `Dockerfile` is updated by hand (Dependabot's Docker ecosystem is not enabled). Both were outside the authorized CI changes | Resolved (P-11b): `image-scan` job and Dependabot `docker` ecosystem; gate per F-46 |
| F-44 | Info | P-11: the Python lock files target Linux and Python 3.12; on Windows the backend checks run in a container (README). Vitest fails to start when the working directory is spelled with a lower-case drive letter on Windows; it runs normally otherwise and in CI. Development-only transitive packages under MPL-2.0 (`certifi`, `pathspec`, `lightningcss`) and CC-BY-4.0 (`caniuse-lite`) are listed in ADR-0011; none is in the runtime image or the built bundle | Documented in README (P-11b) |
| F-45 | Info | P-11 choices beyond the prompt, to confirm: (1) only `/openapi.json` can be enabled, in development; Swagger UI and ReDoc are not offered (they load scripts from a CDN). (2) Unhandled exceptions are turned into the generic 500 body by the request middleware, so that response also carries the request ID and the security headers; logs record the exception class and code locations, never the exception message. (3) An incoming `X-Request-ID` is kept only if it matches 8 to 64 letters, digits, dot, underscore, or hyphen; otherwise a new one is generated. (4) The application reads environment variables only, not a `.env` file. (5) `pyproject.toml` declares no dependencies and no build backend; the image runs the package from `src/`. (6) `npm ci --ignore-scripts` and no dependency cache in CI. (7) Dependabot's pip directory is `/requirements`, not the root. (8) Semgrep's test discovery skips rule files in a folder whose name starts with a dot, so CI names the rule file and the test file explicitly instead of `semgrep --test .semgrep/`; a `.semgrepignore` file keeps the bad examples out of the scan and replaces Semgrep's default ignore list. (9) The dev proxy target defaults to the local API and can be changed with `LEASE_DEV_API_TARGET`. (10) The health indicator checks once when the page loads | Confirmed (P-11b). Item 2 changed as decided: `Cache-Control` is always `no-store`, a handler value is overwritten (test added). New rule recorded: user text never in URLs |
| F-46 | Medium | P-11b: the API image's Debian base (`python:3.12-slim`, Debian 13) carried 56 HIGH findings in operating-system packages on 2026-12-14 (no CRITICAL; Python packages clean). 9 had a fix and are cleared by installing updates at build time; 47 have no fix from Debian (for example in `util-linux`, `ncurses`, `systemd` libraries, `sqlite3`, `perl-base`). By decision of the project lead the `image-scan` gate fails only on findings with a fix; the others are printed in the job log. Not assessed: whether any of the 47 is reachable in the API process. A local test showed that an Alpine base builds from the same lock file and scans with 0 HIGH; switching would change the C library for every later native dependency and needs its own decision. Installing updates at build time also means two builds of the same commit can differ | Open — accepted for now by the project lead; base image choice to revisit before release |
| F-47 | Medium | P-11c (reported by CodeRabbit on the P-11 PR, CWE-532): with WebSocket support at the server's default, an unauthenticated WebSocket upgrade request to any path was rejected by the server itself, which logged the request target **with its query string** through `uvicorn.error`; `--no-access-log` does not cover that line, so the rule "no query string in logs" could be bypassed | Resolved (P-11c): the server runs with `--ws none`; `QueryStringFilter` on the server's loggers; evidence: `tests/unit/test_server_logging.py` (real server, marker never in the log, in both modes) and the same request against the built image |
| F-48 | Info | P-11c: `.gitleaksignore` was added with one fingerprint (commit `ff07747`, `tests/unit/test_server_logging.py`, rule `generic-api-key`, line 31): the public RFC 6455 sample handshake value, committed in a test by Claude Code and reported by Gitleaks in CI. History is not rewritten, so the commit stays; the literal was removed in the next commit. Approved by the project lead during the session. Every other finding is still reported | Open — confirm |
| F-49 | Info | P-12 design to confirm: with `FORCE` on every table and no `BYPASSRLS` role, the two roles that own the `SECURITY DEFINER` functions (`lease_authz_definer`, `lease_maint_definer`) need RLS policies of their own. Their predicate is `pg_has_role(session_user, 'lease_app_rw', 'MEMBER')` (for `maint`: `lease_maint_x`, plus the expiry condition), so the rows are reachable only inside a function called by a member of the runtime group; nobody else can reach them even after `SET ROLE` to the definer role. No policy is `USING (true)`. This is not in database-security.md §5 as originally written | Open — Architect to confirm |
| F-50 | Medium | P-12: there is no way to create the first production administrator. The table owner has no policy and cannot write under `FORCE`; the development seed lifts `FORCE` inside one transaction, which is acceptable for synthetic data only. Related: `authz.grant_role` refuses a role whose permissions the actor does not hold, so the administrator role as seeded (without `contract:read_all`) can never grant `contract:read_all` to anyone. A reviewed bootstrap procedure (the "technical bootstrap role" of OPEN-15) and the answer to OPEN-16 are needed before any non-development environment | Resolved (P-13): `lease_bootstrap` and `authz.bootstrap_*` (T48); `read_all` granted only through the bootstrap path (T49, OPEN-16) |
| F-51 | Medium | P-12: failed logins are limited per tried subject only (5 in 15 minutes, by design without IP addresses, T45). A caller who varies the user name is never locked and writes one `auth_failures` row and one `audit_log` row per attempt without limit. Needs a limit in front of the API (reverse proxy, OPEN-12) or a global cap on login attempts; ADR-0010 does not say which | Resolved (P-13): per-source limit, global circuit, failures audited once per subject and window (T50; ADR-0010 addendum) |
| F-52 | Low | P-12: the API limit per user is a fixed one-minute window with a default of 120 requests, chosen by Claude Code; ADR-0010 gives no number. The window is fixed, not sliding (up to twice the limit across a window boundary) | Resolved (P-13): 120/min/user fixed window, chat 10/min (ADR-0010 addendum) |
| F-53 | Low | P-12: archiving (OPEN-5, decided) is not built. `contracts.status` allows `archived`, nothing sets it, and the `SELECT` policy does not hide archived rows. No role of the running system can insert or change a contract at all yet (by design until ingestion) | Resolved (P-13): `authz.archive_contract` / `unarchive_contract`, archived rows hidden by RLS (T46) |
| F-54 | Low | P-12: `maint.purge_expired` exists and is tested, but nothing schedules it (OPEN-12); until then expired sessions are refused but stay in the table. `audit_log` has no retention or archival rule, and every login attempt, session start and end, denial, and purge adds a row | Resolved in part (P-13): maintenance worker purges every 5 minutes; failed logins aggregated; `audit_log` kept indefinitely (OPEN-13) |
| F-55 | Info | P-12: every authenticated request uses two transactions (session lookup and idle-expiry update through `authz`; then the user transaction) and writes twice (session touch, rate-limit counter). Fine for about 20 users (ADR-0010); to revisit if the write load matters | Open — information |
| F-56 | Info | P-12: the backend routes have no `/api` prefix; the reverse proxy (in development the Vite server) removes it, per ADR-0011. The session cookie is scoped to `Path=/api`, so a deployment whose proxy does not use that prefix must set `LEASE_SESSION_COOKIE_PATH`; otherwise the browser does not send the cookie | Open — information for OPEN-12 |
| F-57 | Info | P-12 choices to confirm: (1) an inactive actor is "no actor" for the `authz` functions (`denied:no_actor`), and that audit row has no actor ID; (2) `assign_contract_city` answers an unknown contract and an already assigned one with the same code, `move_contract` an unknown and an unassigned one; (3) the "last administrator" guard is implemented as "an active holder of `user:manage` must remain" and cannot trigger today, because self-revocation is refused first; (4) grants and policies are all in migration `0006` instead of each table's migration; (5) `lease_ingest` and `lease_fetch` exist as roles without password and without any privilege; (6) spelling variants are not seeded | Open — Architect to confirm |
| F-58 | Info | P-12: `CLAUDE.md` was edited without an explicit authorization in the prompt: the current-phase line, a pointer to the Phase 3a plan, and the paragraph "Before starting database or infrastructure work", which forbade a PostgreSQL server. Rule 3 ("Do not create tables or migrations before Phase 3") was left as written; it no longer restricts anything and could be replaced by a rule about migrations | Open — Architect to confirm or reword |
| F-59 | Info | P-12 test coverage notes: T27 is covered only as "automatic assignment cannot be switched on and nothing can write a suggestion" (the enabled path does not exist). T8 by contract number is covered in SQL, not at the API (there is no lookup by number). T6, T7, T15–T17, T22, T28–T33, T36–T42 belong to later phases. Database tests repair the seeded state through the table owner (`NO FORCE` / `FORCE` in one transaction), never through a superuser | Open — information |
| F-60 | Info | P-12: the contracts list cursor is the last contract number, base64-encoded, in the query string. The application logs paths only, but a proxy access log would record it. Contract numbers are identifiers, not contract text; to decide with the proxy configuration (OPEN-12) whether the cursor should be opaque (for example signed or encrypted) | Open |
| F-61 | Info | P-12: `python-quality` builds the API image to run `migrate` and `seed` through compose (the README path, proven on Linux in CI); `image-scan` builds it again. About one to two minutes of CI time; the jobs could share the image later | Resolved (P-13): one build per run in `python-quality`; `image-scan` removed |
| F-62 | Low | P-12: T14 pins role attributes, memberships, grants, policies, and function settings in `tests/db/snapshots/security.json`. The snapshot is regenerated with `LEASE_UPDATE_SNAPSHOT=1`; a reviewer must read its diff, because a regenerated snapshot makes the test pass by construction. The approved predicates (`tests/db/approved_predicates.py`) are the second, independent pin for policies | Resolved in part (P-13): the PR job summary lists every snapshot change (`snapshot_diff.py`); reading it stays a review duty |
| F-63 | Info | P-13: the job-scoped RLS branch is **not** correlated with the protected row, as F-36 (3) and the Phase 3b plan assumed. PostgreSQL runs it once per statement as a hashed subplan over the open jobs (plan §12), using either partial index on open jobs. Cheaper than assumed; to re-measure at Phase 4 volumes | Open — information |
| F-64 | Info | P-13: the database init script now creates `lease_ingest` and `lease_bootstrap` with passwords, so a Phase 3a development database must be recreated (README "Upgrading from Phase 3a") | Open — information |
| F-65 | Info | P-13 choices to confirm: (1) the role catalogue is reference data in migration 0013 with fixed IDs, and the `administrator` role holds every non-reserved permission, including `contract:archive` and `contract:reprocess`; so `rejected:exceeds_actor` can no longer occur for the administrator (tested with a temporary role); (2) archive and re-process reasons are fixed codes, no free text; (3) the bootstrap subject is `pending:<random UUID>`, not the address; (4) `assign_contract_city` and `move_contract` refuse an archived contract (`rejected:archived`); (5) pages belong to a document version; (6) setting ranges: login window at most 900 s, circuit window 60–450 s | Open — Architect to confirm |
| F-66 | Low | P-13: the circuit tests use real 300-second windows and assume the milliseconds between a test's failures do not cross a window boundary; a rare false failure is possible | Open — information |
| F-67 | Info | P-13: `CLAUDE.md` still says "Plan and what exists: `docs/design/phase3a-plan.md`" under the new phase line; P-13 authorized only the phase line | Resolved (P-14 PR-A): pointer now names the Phase 3b plan |
| F-68 | Low | P-13: while the global circuit is open, a real user who mistypes their own name gets `429` instead of `401`, and an attacker can keep the circuit open with more than 50 failures per 5 minutes. Correct logins are not affected. The production procedure removes the bootstrap password after use, but that step is not verified in any environment | Open — information |
| F-69 | Info | P-14F: the chat screen has no permission to gate it; `chat:query` is not in the permission catalogue. The menu gates Chat on `contract:read` / `contract:read_all` as a presentation stand-in until the backend adds `chat:query` or names `contract:read` as the chat permission (docs/design/frontend-api-needs.md §5) | Open — Architect to decide |
| F-70 | Low | P-14F: the typed mock modules (`frontend/src/mocks/`) are included in the production bundle until the admin and chat endpoints exist; they hold synthetic data only. Remove each mock when its endpoint lands | Resolved (P-15F): mocks load only in development through `frontend/src/ports/`; `src/test/bundle.test.ts` fails if a mock module or `SYN-` value reaches the production bundle |
| F-71 | Info | P-14F: admin actions and chat run on local mocks only and do not persist; no browser check against a running server was made. Screens are covered by Vitest + Testing Library only | Resolved (P-16F): scenarios 1–10 ran in headless Chromium against the development stack and passed (`frontend/e2e/`) |
| F-75 | Low | P-16F: in P-15F the Vite dev server outlived its stopped background task (the task ended the shell, not the `node` process); it kept port 5173 until P-16F found and stopped it. Stop dev servers by process ID, and check the port afterwards | Open — information |
| F-76 | Info | P-16F: the e2e suite is local only and not in CI; it needs the dev stack and Chromium. Adding it to CI needs a compose-based job (a `.github/` change, not in this scope) | Resolved (P-15 PR-3): job `e2e` in `.github/workflows/ci.yml` runs the suite against the compose development stack; it is not in `ci-summary` (not required). Its first runs on GitHub are to be watched before it is made required |
| F-72 | Info | P-15F: `POST /api/search` is a frontend proposal (frontend-api-needs.md §9). Open for the backend (P-14 PR-C): whether `city_name` is the Arabic name, the offset unit for `highlights` (proposed: UTF-16 code units), and the rate limit for search | Open — backend to decide |
| F-73 | Info | P-15F: the dev check used the main checkout's compose project (branch `feat/phase4-ingestion` at the time); starting `api` there made compose recreate `lease-rag-db-1` (data volume kept). Only `api` was started, then stopped and removed; the database container was left running | Open — information |
| F-74 | Info | P-15F: the detail screen accepts only the hyphenated UUID form the API returns, while the server also parses other UUID spellings (no hyphens, braces, `urn:uuid:`). Such addresses show the not-found view without a request; the visible result equals the server's 404 | Open — information |
| F-77 | Medium | P-14 PR-B: the first version of the Stage A0 scan for `/JavaScript`, `/JS`, and `/EmbeddedFiles` followed `/Parent` back-references, so its cost grew exponentially with the page count (about 30 minutes for a 101-page synthetic file): a small crafted PDF could hold a sandbox until its time limit | Resolved in the same PR before it was opened: every object is visited once, the walk is bounded (200,000 objects, larger files are refused), tests added |
| F-78 | Low | P-14 PR-B: the security snapshot (T14) never included the `ingest` schema (added by P-13), so its grants and its six job functions were outside the reviewed snapshot. T23 did check those functions | Resolved (P-14 PR-B): the snapshot covers `ingest`; the six functions of 0016 appear as added in this PR's snapshot diff next to the two new ones |
| F-79 | Info | P-14 PR-B: `CLAUDE.md` still says "Current phase: Phase 3b" and rule 3 / "Before starting…" speak of the current phase; P-14 authorized only the AGENTS.md line and the plan pointer | Resolved (Architect, 2026-12-15): the phase line says Phase 4 — ingestion, local development only; no other line changed |
| F-80 | Medium | P-14 PR-B: the three Stage A sandboxes mount the whole scratch volume and run under one uid, not one job directory each (ADR-0004 asks for a per-job scratch directory). A step compromised by a malicious PDF could read or alter the files of another job in flight. It still has no network, no credential, and no database access; the loader validates every result against a strict schema and cross-checks page counts and the content hash. A per-job mount needs one container per job (an orchestrator, or the Docker socket, which would be a larger risk). For the same reason A0 and A1 are not independent evidence against a compromised step: one uid can write both results (CodeRabbit, PR #16) | **Accepted for development with synthetic data only (Architect, 2026-12-15). Release blocker:** per-job scratch directories (one container per job or equivalent isolation, including between the steps) before any real contract (OPEN-7) |
| F-81 | Info | P-14 PR-B: choices beyond the prompt, to confirm: (1) provisional contract number `DOC-<16 hex>`; the read number is only a field (OPEN-23). (2) The renewal suggestion is the field `previous_contract_number`; the loader links nothing. (3) The loader got `SELECT` on three columns of `cities` and two of `city_variants` (reference data) for the city suggestion — planned in the Phase 4 plan before implementation, not added to make a test pass. (4) No flag on a new document version (OPEN-24). (5) Pages are kept per document version on re-processing. (6) The font's license file names "The Amiri Project Authors" with the project URL and no personal address. (7) Development file store: a compose volume, `<sha256>.pdf` (OPEN-8 stays open). (8) The synthetic PDFs are **not** committed: `.gitignore` refuses every PDF and that guard was left as it is; the ground-truth JSON is committed and `tests/conftest.py` writes the PDFs with the deterministic generator when they are missing (the first CI run of the PR failed on the missing files) | Open — confirm |
| F-82 | Info | P-14 PR-B: on the scanned synthetic contract OCR misreads some values (a unit number, a party name). Expected with Tesseract fast models; such fields are stored with `source = 'ocr'`, the page confidence, and `verified = false`, and need the human verification step that is not built yet | Open — information |
| F-83 | Info | P-14 PR-B: a ShellCheck container image (`koalaman/shellcheck:stable`) was pulled from Docker Hub on the developer machine to lint `scripts/ci/ingest_smoke.sh` once; it is not part of the repository or of CI (actionlint runs ShellCheck on workflow `run:` blocks only, not on script files) | Accepted after the fact (Architect, 2026-12-15). Rule from now on: a new image, development tools included, is pinned by digest and named in the report before it is pulled. Linting `scripts/**/*.sh` in CI stays a suggestion |
| F-84 | Medium | P-14 PR-B (CodeRabbit, PR #16): the job functions of 0016 accept a heartbeat, a failure, or a completion from whoever names the job's worker label while the lease is live; they do not know which claim it was. With one shared label (`loader-1`) a loader that was replaced, or a second one, could finish or fail the other's claim, and a reclaimed job reused its scratch path, so a late step of the earlier attempt could publish into the new attempt | Resolved for the cases above in the same PR: each loader process adds a random part to its label, each attempt gets a scratch directory of its own, tests added. Remaining (Low, open): a claim generation in the job functions would make this independent of labels; it needs a migration of the Phase 3b functions |
| F-85 | Low | P-14 PR-B (CodeRabbit): a loader stopped hard after its commit, or whose job then became dead, left the PDF copy and the intermediate text on the scratch volume with nothing to remove them (ADR-0004 asks for deletion) | Resolved in the same PR: a running loader removes scratch directories older than the Stage A time limit plus one lease. Limit to know: nothing is removed while no loader runs |
| F-86 | Low | P-14 PR-B (CodeRabbit): the loader was on the default compose network, which has a route out; ADR-0007 gives the credentialed loader no internet egress. Also: the loader read a Stage A result with a blocking open after a separate type check, so a sandbox could stall it with a FIFO | Resolved in the same PR for development: network `ingest-db` (`internal: true`) for the loader and the register tool; the result is opened without waiting and without following a link and must be a regular file. No production network exists to verify |
| F-87 | Low | P-14 PR-B (CodeRabbit, second round): the 20 MiB limit was applied by Stage A0 only, after the register tool had read the whole file into memory and stored it and the loader had copied it to scratch. Also: an entry planted in the scratch root by a sandbox (a link that cannot be examined) could stop the loader's sweep and so every claim; any error while opening a result was treated as invalid output and failed the job for good | Resolved in the same PR: the register tool reads at most the limit plus one byte and answers `rejected:too_large` without storing or registering; the loader refuses a stored file over the limit before copying it (`input_too_large`); the scratch root is listed without following links and entries that cannot be examined are left out (loader and sandboxes); only a link, a FIFO or a directory at a result path counts as invalid output. Open (Info): an original refused by Stage A stays in the file store — who removes it is part of OPEN-5 and OPEN-8 |
| F-88 | Medium | P-14 PR-B (CodeRabbit): `ingest.enqueue_document` makes a new version the contract's latest version at registration. Until Stage A has validated it (and for good if Stage A refuses it) the contract detail shows no page count and a re-processing request targets the new document, not the last one that succeeded | Resolved (P-15 PR-1): a version is current only after it was loaded with searchable text; the contract detail counts the pages of the current version. Tests: `test_a_version_becomes_current_only_when_it_is_loaded_with_text`, `test_a_newer_version_that_fails_keeps_the_current_one_and_needs_attention` (`tests/db/test_ingest_pipeline.py`). Re-processing still targets the highest version (F-99) |
| F-89 | Low | P-14 PR-B (CodeRabbit): pages are kept per document version (F-81 item 5), so a re-processing run writes new fields and chunks while the page rows keep the text source and OCR confidence of the first run. Nothing reads these values for an access or verification decision today | Resolved (P-15 PR-1): a run that becomes current rewrites the text source and OCR confidence of its page rows. Test: `test_reprocessing_replaces_the_current_run_and_the_pages_follow_it`. The evidence of earlier runs is not kept (F-102) |
| F-90 | Medium | P-14 PR-B (CodeRabbit): whoever holds the `lease_fetch` credential can register a new version for any existing source item ID, which then inherits that contract's city and archive state; the function checks the caller's group and the argument shapes, not which items the caller owns. The development register tool uses the file name as the item ID, so two different files with one name become versions of one contract | Resolved (P-15 PR-1, migration 0023): `ingest.enqueue_document` registers a new item and refuses an existing item ID; `ingest.enqueue_version` needs the eTag of the item's latest version; the development tool takes `--item` and no identity from the file name. Tests: `test_f90_a_new_file_under_an_existing_item_id_is_refused`, `test_f90_a_version_needs_the_etag_of_the_items_latest_version`, `test_f90_the_etag_of_an_older_version_is_not_enough`, `test_f90_a_version_call_without_an_etag_is_an_invalid_argument`. Limit: F-101 |
| F-91 | Info | P-14 PR-B (CodeRabbit): a re-processing request for a contract of the development seed is now claimed by the loader and ends dead with `stored_file_missing`, because the seed has rows and no PDF | Open — information; the refusal is the intended outcome for a missing original (tested). README says so; a seed with stored synthetic PDFs is possible later |
| F-92 | Info | P-14 PR-B against the decisions on OPEN-23 and OPEN-24 (2026-12-15): no contradiction in what is built, but three gaps for the implementation prompt. (1) There is no confirmation queue for the number: `authz` has no function that replaces `DOC-…`, and `contracts.contract_number` is unique, so a confirmed number that already exists needs a rule. (2) A "new version" is recognized today by the source item ID (ADR-0007), not by "the same confirmed number uploaded again"; the two can differ (a re-upload as a new item). (3) The latest version is the highest version number at registration, before validation (F-88), while OPEN-24 lets retrieval use only the latest version | Open — input for the later prompt (administrator queue API and statuses); nothing changed in this PR |
| F-93 | Medium | P-14 PR-C: the GIN index on `contract_chunks.search_tsv` (asked for by the prompt) is not used by the search query. The text-match operator is not leakproof, so under row level security PostgreSQL evaluates it only after the policy's conditions and never as an index condition; the query scans the caller's visible chunks and filters them (5 ms on 118 chunks, `EXPLAIN ANALYZE`; no measurement at about 1,000 contracts). The index costs writes and gives nothing today (CLAUDE.md rule 13 asks for a real plan) | Kept (P-16 PR-2, decision rule of the Architect): keyword p95 at 50,010 chunks, alternating runs with and without the index, was more than 10% slower without it for three query kinds on average (city number +17%, city name +18%, read_all common +25%), so the index stays and no destructive migration is proposed. No plan uses the index; the run-to-run spread is larger than the 10% band (phase6-plan.md section 9). Earlier: Measured (P-15 PR-3, phase5b-plan.md section 14): 1,000 contracts, 50,000 passages. The index is never used, with bitmap scans allowed or off. After the fix of F-107, `POST /search` p50/p95 is 234–492 / 311–593 ms for a city user (two of ten cities) and 924–2,224 / 1,095–2,443 ms for a read-all user. p95 is above 300 ms without the index too, so the index is **not** proposed for dropping on these numbers; proposal: make the statement meet the target first (candidate passages by the rarest terms), then drop the index in a destructive migration. Open — Architect to decide; decided 2026-12-16 (§4): drop or keep after the P-16 measurement (F-108) |
| F-94 | Low | P-14 PR-C: the search limit needs a second value in the CHECK constraint on `rate_limit_state.limit_name`. Replacing a CHECK constraint contains `DROP CONSTRAINT`, which the migration runner refuses unless the file is named `*.destructive.sql` and "approved in review". Migration `0021_search_rate_limit.destructive.sql` does only that, deletes nothing, widens the allowed names from `api` to `api`, `search`, and was added to the approved list in `tests/unit/test_migrations.py` by this PR | Resolved — approved by the Architect 2026-12-16 (§4) |
| F-95 | Low | P-14 PR-C: chunks written before migration 0020 have an empty `search_text` and are not found by search; the normalization lives in Python, so the migration cannot fill it. Only development databases exist | Resolved (P-15 PR-1): `python -m lease_rag.infrastructure.backfill_search_text`, an idempotent deployment step. Test: `test_f95_the_backfill_fills_search_text_and_records_the_current_run`. How it runs: F-100 |
| F-96 | Info | P-14 PR-C: recall@3 is 1.00 and recall@1 is 0.67 on 48 synthetic questions, but every question names its contract and all synthetic contracts share one template; the first hit is often another page of the right contract. With frequency ranking alone recall@10 was 0.58: common words outweighed the contract number, fixed by rarity weights counted over the caller's visible rows. The loader also adds the contract's number, parties, and unit to each chunk's search text (not to the displayed text) | Progress (P-16 PR-2): 20 paraphrase questions that do not reuse the clause wording; hybrid recall@1 0.94 (keyword 0.56), paraphrase recall@5 1.00 (keyword 0.95). Still one template; real wording after OPEN-7. Earlier: Open — the next evaluation needs questions that do not name the contract and contracts with varied wording; real wording can only be judged after OPEN-7 |
| F-97 | Medium | P-14 PR-C (CodeRabbit; Architect decision 2026-12-15 in §4): search does not know which extraction run is current. It takes, per contract, the highest **loaded** document version and of it the newest run that **wrote chunks**. So (1) a newer successful run of the same version that wrote no chunk leaves the passages of the run before it searchable, and (2) while a newer version is registered but not loaded, or its extraction failed, the passages of the older version are still returned. Both contradict the decision ("stale answers from an old version are worse than no answer") | Resolved (P-15 PR-1, migration 0022): the loader records the current run and the current version on the document row in the transaction of the chunks; search uses only those; a database trigger refuses a run that did not succeed or has no searchable text. Tests: `test_a_version_becomes_current_only_when_it_is_loaded_with_text`, `test_a_late_run_of_an_old_version_does_not_take_the_contract_back`, `test_a_run_without_searchable_text_is_not_current_and_needs_attention`, `test_a_first_version_without_text_leaves_the_contract_without_a_current_version`, `test_a_job_that_ends_dead_marks_its_version`. No runtime grant was widened One difference from the 2026-12-15 decision in §4, as P-15 §A specified it: a run without searchable text does not become current, so the version and run that were current stay searchable (and the version is marked "needs attention"), instead of nothing being shown. Architect to confirm that P-15 §A replaces that part of the §4 row (review of #20) |
| F-98 | Info | P-14 PR-C (CodeRabbit; Architect decision 2026-12-15 in §4): for a holder of `contract:read_all`, chunks visible only through that permission take part in the term weights and so in the order of results without an audit row | Resolved as decided: every contract of which a passage is returned only through `read_all` is audited in the transaction of the read (built before the decision; tests added for exactly one row, for none on a city-scoped result, and for no result when the audit row cannot be written). Ranking influence alone: accepted, documented in rbac-authorization.md |
| F-99 | Info | P-17F: e2e scenario 6 against the real `POST /api/search` was not run: no development stack with PR #17 was available. It skips on `404`/`405`; run it once PR #17 is merged | Resolved (2026-12-16): scenario 6 ran (not skipped) and passed on an isolated stack built from main (project `lease-rag-e2e`) with the four synthetic PDFs ingested and two assigned to Riyadh through `authz.assign_contract_city`: 10 results for user A, all in A's cities, each rendered. The test now also requires every returned row to render, or the empty state when there are none |
| F-100 | Low | P-15 PR-1: the backfill job (F-95) and the existing-row step of the current version run with the migration login as the owner role, in a transaction in which row level security of `contract_chunks`, `contract_fields`, `contract_documents` and `extraction_runs` is not forced for the owner. Contract text is read into the job's memory to compute the search text; nothing is logged but counts. The same pattern exists in migration 0013 and in the development seed. A SQL migration could not do it (a repository test refuses a migration that lifts forced row level security, and the normalization lives in Python) | Open — to accept as a deployment step, or to replace by re-processing before any long-lived environment |
| F-101 | Info | P-15 PR-1: there is one fetch login. "Owning" a source item is therefore proof of knowing the eTag of its latest registered version, not a per-login namespace. Whoever holds the fetch credential **and** the item's current eTag can still register a version. The eTag of the development tool is derived from the file content | Open — per-source logins or namespaces belong to the Graph fetcher (Phase 4b) |
| F-102 | Info | P-15 PR-1: page rows now follow the current run (F-89), so the text source and OCR confidence of earlier runs of the same version are overwritten. Fields and chunks of earlier runs are kept | Open — information; page evidence per run needs a destructive change of the page key |
| F-103 | Low | P-15 PR-2: `renewed_by` on `/contracts` names the renewing contract (ID and number) to every caller who can read it. For a holder of `contract:read_all` who reads that second contract only through that permission, no `contract.read` audit row is written for it (the row is written for the listed contract only) | Resolved (P-15 PR-2, review of #21): the renewing contract named in a row is audited as a `contract.read` with reason `read_all` when the caller reads it only through that permission. Test: `test_the_renewing_contract_read_through_read_all_is_audited` |
| F-104 | Low | P-15 PR-2: `cities.is_active = false` is enforced where this prompt changes data: a confirmation into the city and a new grant of it through `PATCH /admin/users/{id}` are refused, and `GET /cities` leaves it out. The older functions `authz.assign_contract_city`, `authz.move_contract` and `authz.grant_city` (no route calls the first two) do not check the flag; existing contracts, grants and suggestions of the city stay as they are Decided 2026-12-16 (§4) and applied in the same pull request: `authz.assign_contract_city`, `authz.move_contract` and `authz.grant_city` refuse an inactive target city (`invalid_city`), the loader's city list holds active cities only (policy `cities_loader_select`; variants of a city outside the list are ignored), and the confirmation queue shows no suggestion of an inactive city. Tests: `test_f104_an_inactive_city_takes_no_new_contract_and_no_new_grant`, `test_f104_contracts_of_an_inactive_city_stay_readable_and_can_be_moved`, `test_f104_an_inactive_city_is_not_suggested`, `test_the_queue_shows_no_suggestion_of_an_inactive_city` | Resolved (P-15 PR-2) |
| F-105 | Info | P-15 PR-2: no route or function sets `contracts.renews_contract_id` (`authz.link_renewal` of ADR-0006 is not built; the confirmation body has no such field). The status `renewed` is derived and tested with seeded and test data only | Resolved (P-16 PR-3): migration 0027 `authz.link_renewal` and `authz.confirm_renewal`; `renews_contract_id` on the confirmation (404 unreadable, neutral 409 conflicts); tests in `tests/db/test_renewal_links.py`. Earlier: Open — decided 2026-12-16 (§4): `authz.link_renewal` in P-16 |
| F-106 | Info | P-15 PR-2: contracts that exist before migration 0024 keep `number_confirmed_at` empty, so they do not make another contract `renewed` until confirmed. Only development databases exist; the seed marks seeded contracts with a city as confirmed, and a recreated database needs nothing. Also: the audit row of a confirmation holds the old and the new contract number (required by OPEN-23), the first contract-derived value in `audit_log.detail` | Open — information |
| F-107 | High | P-15 PR-3 (found by the F-93 measurement): the search statement merged by P-14 was quadratic in the number of matched passages (a nested loop between the matched passages and their scores). At 50,000 passages it took 8 to 9 s for a city user and about 300 s for a read-all user; the runtime role's statement timeout is 5 s, so `POST /search` would have failed at the target size. Only development databases with a few hundred passages existed | Resolved (P-15 PR-3): the ranking is one pass with the same formula and order. Tests: `tests/db/test_api_search.py` (all), `test_generated_contracts_are_current_searchable_and_city_scoped`; recall unchanged; numbers in phase5b-plan.md section 14 |
| F-108 | Medium | P-15 PR-3: after F-107 a search still costs time in proportion to the passages the caller can read (about 30 to 50 microseconds each): p95 up to 0.6 s for a city user with 10,000 passages and up to 2.4 s for a read-all user with 50,000, above the 300 ms target. A query of ordinary words matches almost every passage, and every match is ranked. Measured on one laptop with synthetic text; real contract text may differ | Resolved (P-16 PR-2): migration 0026 `search_keys` and candidates by rarest terms. Keyword p95 at 50,010 chunks 136–202 ms city user, 283–367 ms read_all (was 311–593 / 1,095–2,443); hybrid 208–641 / 409–815 over four runs, within target in two (phase6-plan.md section 9, F-118). Earlier: Open — decided 2026-12-16 (§4): "candidates by rarest terms" in P-16, targets p95 ≤ 300 ms city user and ≤ 800 ms read-all at 50,000 passages; the index drop (F-93) is decided after that measurement |
| F-109 | Info | P-15 PR-3: (1) the `e2e` job has not run on GitHub before this pull request and the Playwright suite was not run locally against the PR-2 API changes; it is not required. (2) `npx playwright install --with-deps chromium` downloads the browser build named by the locked Playwright version and installs system packages on the runner; the download is not checksum-pinned by this repository. (3) `frontend/e2e/README.md` and `frontend/playwright.config.ts` still say the suite is not part of CI (frontend files, not changed here). (4) `.coderabbit.yaml` cannot force a review of a very large pull request: the schema has no such setting; CodeRabbit reported "skipping" on PR #20 | Open — information; (3) for the frontend agent |
| F-110 | Info | P-15 (review of #21): (1) fixes for concurrent schedules — the city row locks of the active check (review of #22), the `duplicate` answer of `authz.add_city` and `authz.update_city` on a unique violation, `FOR NO KEY UPDATE` in `authz.update_user` — have no automated test that reproduces the interleaving; the suite has no two-connection harness. The loader's contract lock has one: after a follow-up of the review it is taken before the load writes anything (held after the document row was written, it could deadlock with the loader of a higher version), and `test_a_load_waits_for_the_contracts_lock_before_it_writes_anything` checks that; two loaders finishing together are still not run end to end. (2) Not done, answered in the pull request: a second run with different text in `test_reprocessing_replaces_the_current_run_and_the_pages_follow_it`; item IDs of the smoke script that would let it run on a database where the README's example was registered (the smoke run is for a database of its own) Indexing a contract's identifying values once per run instead of per chunk was raised again on #20 and is done there (`chunk_search_text` takes the indexed context) | Resolved (P-16 PR-3): two-connection harness `tests/db/concurrency.py` (the second transaction is confirmed waiting for a lock before the first commits); races for renewal links, confirm vs assign, two confirmations, and two loaders promoting two versions together. Earlier: Open — decided 2026-12-16 (§4): a two-connection concurrency test harness in P-16 |
| F-111 | Info | P-15 PR-1: `authz.request_reprocess` still targets the highest document version, not the current one. With the current-version rule this retries a newer version that failed, and re-processes the current version when it is the highest. An older current version cannot be re-processed while a newer failed version exists | Open — Architect to confirm or change (phase5b-plan.md section 3.4) |
| F-112 | High | P-15 (CI, Trivy image scan of the API and ingestion images): CVE-2026-76642 in util-linux (packages `bsdutils`, `libblkid1`, `liblastlog2-2`, `libmount1`, `libsmartcols1`, `libuuid1`, `login`) of the `python:3.12-slim` base image pinned by digest in `Dockerfile` and `Dockerfile.ingest`. Status "affected", no fixed version published; the CI job passes because unfixed findings do not fail it | Open — accepted for development with synthetic data only (Architect, 2026-12-16, §4). **Blocks real data.** Bump the base image digest when a fix is published |
| F-113 | Info | P-15 (review body of #20): (1) the contract detail screen shows `page_count` of the current version without saying that a newer version is pending: the detail parser ignores `newer_version_pending`, and the search screen does not show it either (frontend work, see frontend-api-needs.md §9). (2) A loader of a build before migration 0022 that is still running, or started again, after the upgrade finishes jobs without setting the current run and version, so its chunks stay out of search; the backfill does not move a contract that already has a current version. The README rule (loader stopped from before `migrate` until the backfill has finished) covers the upgrade; a rollback to an older loader is not supported. Development databases hold synthetic data only. (3) Review of #22: whether a read counts as "only through `contract:read_all`" (and is audited) is decided from the permissions in the request's principal, loaded at the start of the request; a role taken away during the request is not seen by that decision (the city grants are read in the statement). This holds for every repository path, not only the versions and needs-attention lists | Open — (1) for the frontend agent; (2) to be part of the deployment runbook before real data; (3) Architect to decide whether permission checks move into the reading statements |
| F-114 | Info | P-16 PR-1: the embedder image is 2.95 GB (PyTorch CPU, plus scipy and scikit-learn that sentence-transformers requires and this service does not use) and its CI job downloads about 0.7 GB per run; the e2e job builds it too | Open — options: a slimmer runtime (ONNX Runtime with the model's ONNX export, a new dependency to approve), or a cached image build in CI |
| F-115 | Low | P-16 PR-1: `requirements/embedder.txt` is locked with uv for linux x86-64 and Python 3.12 only; the other lock files come from pip-compile. Dependabot recompiles pip lock files with pip-compile, which may rewrite this file in its own format or fail on the PyTorch index | Open — watch the first Dependabot update of the file; decide whether the embedder lock is excluded from Dependabot and updated by hand |
| F-116 | Info | P-16 PR-1: the spike's evidence is synthetic: 12 contracts of one template, 117 chunks. The hybrid recall and the weights (keyword 1.0, vector 0.7) can only be confirmed on real wording after OPEN-7; e5-base meets the limits too and is the measured fallback | Open — re-run `spikes/embeddings` on real text when OPEN-7 allows |
| F-117 | Info | P-16 PR-2: the keyword statement counts at most 16 distinct terms of a query (one bit each in the term mask); later terms are ignored, not refused. Search input is limited to 500 characters, and the evaluation questions have fewer than 16 terms | Open — information; raise the mask to 32 bits if real queries need it |
| F-118 | Low | P-16 PR-2: hybrid p95 at 50,010 chunks was within target in two of four runs on one laptop; in the others single query kinds reached 641 ms (city user, target 300) and 815 ms (read_all, target 800) while other work ran on the machine. Parts: embedding about 30 ms, vector statement 25 ms (city) / 91 ms (read_all), keyword statement 85 / 207 ms (p50) | Open — proposal: embed the query concurrently with the keyword statement (about 30 ms), and measure on the target host (OPEN-12) |
| F-119 | Info | P-16 PR-3: migration 0027 adds a unique partial index on `contracts.renews_contract_id`; the non-unique partial index of 0004 on the same column and predicate is now redundant (it costs writes only on the rare rows with a renewal) | Open — drop it in a `*.destructive.sql` migration when convenient, for approval |
| F-120 | Info | P-16 PR-3: ADR-0006, `docs/security/rbac-authorization.md`, `docs/security/database-security.md` and the rbac-authorization and database-security skills name the permission `contract:link_renewal` for `authz.link_renewal`; it is built with `contract:assign_city`, as decided on 2026-12-16 (§4, F-105) and asked by P-16. No `contract:link_renewal` permission exists in the catalogue | **Fixed (documents)** 2026-12-20, P-17 PR-3 part 2: ADR-0006, `rbac-authorization.md`, `database-security.md` and the rbac-authorization skill name `contract:assign_city`, per the Architect's PR-3 scope |
| F-121 | Low | P-19F: `GET /api/cities` needs `contract:assign_city` or `city:manage`. A user who holds only `user:manage_cities` cannot list the cities to grant; the users screen then offers only removing the user's present cities | Fixed in the backend by P-17 PR-2 (migration 0029, `authz.list_active_cities()`; `GET /api/cities` now allows `user:manage_cities`). Open for the frontend: drop the removal-only fallback |
| F-122 | Info | P-19F: the prompt asks for an optional "renews contract" field on confirmation "when the backend offers it". `ConfirmIn` has no `renews_contract_id`, so the field is not shown | Resolved (P-19F update): #26 added optional `renews_contract_id`; the confirm form has the optional field «يجدد عقد رقم» |
| F-123 | Info | P-17 PR-1: the egress allowlist of the hosted chat model (the API reaches the configured host on port 443 and nothing else) is documented (ADR-0014, phase7-plan.md §3) but not enforced in the development compose stack: the API container sits on the default network with an unrestricted route out. The adapter itself connects only to the configured host (no proxy, no redirects) | Open — enforce with a firewall or egress proxy in the first deployed environment |
| F-124 | Low | P-17 (CodeRabbit CLI review of #29): migration 0028 grants `lease_app_rw` SELECT, INSERT and UPDATE on `app.chat_limit_state` (own-rows RLS, ENABLE and FORCE). `.coderabbit.yaml` says the runtime role must not gain table privileges and changes go through SECURITY DEFINER functions. The table holds counters only (user, kind, amount, times), no contract data, and copies the approved design of `app.rate_limit_state` (0006) | **Resolved (decision)** 2026-12-20, Architect: keep the direct grants on both limit tables; `.coderabbit.yaml` rule narrowed; `database-security.md` updated (§4 row) |
| F-125 | Low | P-21F: a citation chip opens a panel with the cited passage (`snippet`, city, page) from the `citations` event, and a link to the contract; there is no `GET /api/contracts/{id}/pages/{page}` (frontend-api-needs.md §6), so the full page text cannot be shown. Numbered F-125 after F-123/F-124 on main | Open — backend decides whether to add the page endpoint |
| F-126 | Low | P-21F: the CI `e2e` job starts the compose `api` without `LEASE_LLM_PROVIDER` (compose.yaml passes none), so `POST /api/chat` answers 503 there and the chat answer path (stream, citations, panel) is never exercised in CI. Steps: run the e2e job; scenario 17 logs the skip «no chat model configured». E2E 8 and 17 now accept the 503 and assert the neutral message. The first CI failure on #31 was a 404 (main had no /chat before #29) | **Fixed** (2026-12-20, `fix/e2e-fake-llm`): compose passes `LEASE_LLM_PROVIDER` to the development `api` only (default `none`); the CI e2e job sets `fake` and `E2E_CHAT_MODEL`, so a 503 fails scenarios 8 and 17; the settings refuse `fake` outside development and test (tests) |
| F-127 | Medium | Local test 2026-12-20: the database test suite deletes sessions and grants after every test and ran against the same database as a running demo, so the project lead was sent to the login page at every click. Nothing stopped the suite from running against any database it could reach | **Fixed** (`fix/test-db-guard`): the suite refuses a database without the superuser-set marker `lease.test_database = on` (`scripts/dev/mark-test-db.sh`), checked on the first connection before any reset; CI marks its own database; README "Run a demo" (own compose project); E2E 18 |
| F-128 | Low | P-22F: the login form posts to `POST /api/auth/login` `{username, password}`, but no backend PR for the password login existed when it was built; the contract is assumed (frontend-api-needs.md §1). Until it exists the form answers «غير متاح بعد» on the 404, and the development picker stays available on a Vite development server only | Resolved 2026-12-20 — #37 built the route as assumed (200 `{must_change_password}`, one 401, 429 with Retry-After); the form uses it, and the change-password step of #37 is in the branded shell |
| F-129 | Info | P-22F: ADR-0011 says "system font stack, no font files"; the P-22F prompt asks for self-hosted Cairo (SIL OFL). Cairo 5.3.1 woff2 subsets (Arabic, Latin; 400/600/700; about 86 KB) are vendored in `frontend/src/assets/fonts/` with `OFL.txt`, copied from the npm package `@fontsource/cairo` (download approved by the project lead in chat on 2026-12-20; not a dependency). Still nothing from a CDN | Open — Architect to amend ADR-0011 (font files allowed when vendored with their licence) |
| F-130 | Info | P-23F: PR #41's `frontend-api-needs.md` §5 says the client shows each number of `done.ungrounded_numbers` as not verified; the P-23F prompt says it is internal and must not be shown (the server drops ungrounded sentences). The frontend follows the prompt: the list is validated (array of strings) and discarded. Update 2026-12-21: #41 changed it to an internal integer count; the frontend accepts the field with any value, ignores it, and never fails the answer on it. Also: the API's `fake` chat model is `FakeProvider` (no tools); `FakeToolProvider` is used only by Python tests, so no E2E can exercise the `results` event yet. Architect to settle the display rule and whether the dev stack gets a tool-calling fake. | **Resolved** 2026-12-21 by #41: §5 says internal count, never shown; `LEASE_LLM_PROVIDER=fake_tools` added for E2E |
| F-131 | Low | P-19 PR-C: on the realistic synthetic set, hybrid recall@1 falls from 0.94 to 0.75 (paraphrase 0.85 → 0.50) and one scanned contract's vacating clause (page 3) is found at no k. Varied wording, shuffled sections and OCR of rougher scans; the extractor needed two fixes (Hijri-first dates, `أولا:` headings) | Open — a ranking and OCR follow-up; real wording only after OPEN-7 |
| F-132 | Info | P-19 PR-C: the prompt asks to "regenerate the dev seed". The fixed seed `lease_rag.dev.data` (SYN-0001..0010, no extracted fields) is what the DB tests assert on, so it is unchanged; the realistic set reaches the development database through the evaluation (ingested, city unassigned), so city users do not see it and the agentic chat has no rents to aggregate there | Resolved — Architect said yes; `lease_rag.dev.demo_corpus` ingests the set into a demo DB (refuses a marked test DB) and confirms each contract's city via `confirm_contract` (audited); verified 40 of 40 on a fresh local DB; README "Run a demo" |
| F-133 | Medium | P-19 PR-B: the number-grounding rule checks digits only. A number written in words («خمسون ألف ريال», «عقدان») is not compared with the tool results, so an invented amount or count in words is not dropped | Resolved in P-20 (`feat/p20-number-words`): number words are normalized before comparing (`chat/number_words.py`) |
| F-134 | Low | #44 review: `LEASE_RATE_LIMIT_CHAT_PER_MINUTE` accepted up to 1000 in any environment; a raised chat limit was meant for the e2e and eval stacks only | **Fixed** (`chore/groq-preset`): above 10 is refused unless `LEASE_ENVIRONMENT` is development or test; unit test |
| F-135 | Low | The `results` event did not say which filters the tool applied; the client could only show the model's wording of them | **Fixed** (`feat/results-filters`): `results.filters` from the applied, normalized filters; fixed keys, cities the user may read only, no free text, no IDs |
| F-135 | Info | Applied-filter chips on chat results: the `results` event has no filters; the normalized applied filters («المرشحات المطبقة: …») go only into the tool text for the model, so the frontend cannot show what the server applied without parsing model text (not done). Proposed: `results.filters` with only the applied keys of `status`, `city`, `start_from`, `start_to`, `end_from`, `end_to`, `rent_min`, `rent_max`, `tenant`, `property` (dates ISO, amounts numbers, as `_applied` normalizes them) | Superseded: fixed by #50 (see F-135 Low row) |
| F-136 | Medium | Applied migrations were edited (0022 in 6236d3f, 0024 in 87a946f): a database that applied the old files cannot migrate (checksum refused), and the schema differs between databases | **Fixed** (`chore/migrations-immutable`): CI fails a PR that modifies, renames or deletes an existing migration; rule in the database-security skill; dev DB recreated |
| F-137 | Info | Dependabot #1-#3: GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940), Pillow <= 13.0.0, `ImageMath` integer division/modulo can crash the process. `ImageMath` is not used; Pillow is dev/test only (via `reportlab`, `requirements/dev.txt`) and in the PDF spike, not in the runtime or ingest images. No patched version exists | **Open** (accepted, alerts left open, project lead 2026-12-22): bump via the hashed locks when a fix ships. Semgrep rule `lease-rag-no-pil-imagemath` flags any future use |
| F-138 | Medium | An ingested contract had no dates where the application reads them: ingestion stores the start and end date as extracted fields, and nothing sets `contracts.effective_from` / `effective_to` (only the fixed dev seed did). The contracts list showed no dates, an ended contract stayed "active", and every chat date filter skipped it (the 40 demo contracts on the dev DB). Also: a scan that lost the colon after a date label gave no date field; `rent_min: 0` left out contracts with no rent read | **Fixed** (#63): the list, the contract page and the chat facts read `COALESCE(row date, extracted Gregorian date of the current version)` under RLS; the date-line rule accepts a lost colon; `rent_min <= 0` is no filter. The unconfirmed use of extracted values is F-139 |
| F-139 | High | Extracted start date, end date and annual rent are used as the contract's values (list, status, chat filters and totals) without any person confirming them: a misread end date makes an ended contract "active", a misread rent enters every total. **Blocks real data (go-live)** | **Open** (project lead and Architect, 2026-12-23). Now (#63): the contracts API marks such dates (`unconfirmed`). To build after #63: the admin confirmation step also confirms or corrects the three values, audited; plan in `docs/design/p21-confirm-dates-rent-plan.md`, decisions in OPEN-26 (decided 2026-12-23) |
| F-140 | High | No malware scan exists between an uploaded or synced PDF and the document store. OPEN-28 (5) requires ClamAV in a separate container, between quarantine and store, before real data. **Blocks real data (go-live)** | **Open** (project lead and Architect, 2026-12-23): to build with the upload path of P-23 (`docs/design/p22-p24-plan.md`); may be switched off in development, never in production. **2026-12-28 (project lead): the real ClamAV is postponed.** P-23 builds the mover, the `clamd` service and its configuration, tested against a fake scanner only; the image (`clamav/clamav:1.5.5_base`, pinned by digest) was not pulled and never ran, so nothing about the real scanner is verified (start, health check, EICAR, memory). The development stack runs with `LEASE_UPLOAD_SCAN=off`, which the mover refuses outside development. **Still open and still a go-live blocker: no real contract is uploaded before the real scan has passed** |
| F-141 | High | The confirmation screen has no picture of the contract page. The API serves the extracted value, its page number and its confidence (`GET /api/admin/contracts/{id}/terms`), and no page image; whatever is shown beside a value comes from the same extraction. For a scanned contract the administrator compares OCR output with itself, and an OCR error is confirmed as fact. OPEN-26 decision 3 requires the PDF page beside the values. **Blocks real data (go-live)** | **Open** (project lead and Architect, 2026-12-24): design in `docs/design/page-images-plan.md` (images made in the Stage A sandbox, one endpoint by contract ID and page number under RLS); decisions in OPEN-30 (decided 2026-12-24). Design approved; not built yet |
| F-142 | Medium | `GET /api/admin/contracts` can end in the 10-second statement timeout (`500`) right after a bulk load, before PostgreSQL has refreshed its statistics. Measured on the P-23 branch with 1,010 synthetic contracts and 301 renewal links: 5 of 32 requests timed out before `ANALYZE`; none after it (p95 83 ms). The same happens with the code of `main` (the query plan, not the P-23 change). The first load of the real contracts is such a bulk load | **Open** (found 2026-12-28, P-23): **approved (Architect, 2026-12-28)**: `ANALYZE` after every bulk load and restore. Done on the P-23 branch: `refresh_statistics` in the load generator and the two backfill tools; the step is in the deployment plan (8.3, 12 and the rebuild runbook). **Open until** it has been done once on the real first load |
| F-143 | Informational | `tests/db/test_page_images.py::test_the_loader_stores_a_picture_of_every_page_with_the_lineage_of_the_page` needs Tesseract and has no skip for a machine without it: it fails there with `a2_crashed` instead of being skipped like the other OCR tests (`LEASE_REQUIRE_OCR_TESTS`). CI installs Tesseract, so CI is not affected | **Open** (found 2026-12-28, P-23): a test-only fix on its own branch |
| F-144 | Medium | Stage A2 answers `ocr_failed` for every `OSError` and `SubprocessError` of an OCR call (`run_a2` in `ingestion/steps.py`; on `main` before P-23), so a fault of the environment (no temporary file, the engine cannot start) is not told apart from a page that cannot be read. The loader does not retry it. For an upload, `a2_ocr_failed` reads `no_readable_text`: a sound file can be refused, and the same file from the same user answers the earlier upload for 7 days. An administrator's reprocess is the way out today. Raised by the CodeRabbit review of #88 | **Fixed** on `fix/uploads-followups` (decided by the Architect, 2026-12-29): an OCR call that fails is `ocr_unavailable` (no binary or language data, no memory, no disk, a killed process, a timeout; the loader tries again) or `ocr_error` (cause not known); both read `try_again_later`, for uploads and for the folder sync alike. Stage A2 no longer answers `ocr_failed`. A page without readable text is read with no text and refused as `no_searchable_text` |
| F-145 | Medium | A database error that hit every file made the upload mover reject every waiting upload: each pass counted the error against each file, and after three passes all ended as `upload_again` and their files were deleted. Seen on a test database with a missing column privilege (2026-12-28) | **Fixed** on `fix/uploads-followups`: errors of the permission, configuration and resource classes block the pass and count against no file; another database error counts only if the database answered for another file in the same pass, or it is a data error (`docs/design/p23-uploads-design.md` 3.4). A blocked pass rejects and removes nothing. **Open part:** the alarm "mover blocked for 10 minutes" is on the monitoring list of the deployment plan; no monitoring exists yet |
| F-146 | Low | The first five runs of a list statement on each new database connection are slow for a user who reads everything: `GET /api/admin/contracts` (default order, and ordered by end date or rent) took 0.7 to 1.0 s five times, then 37 ms; a chat question that lists contracts took 1.5 to 1.8 s five times, then 110 ms. Measured on the load test of P-23 (2026-12-29: 1,038 synthetic contracts, one laptop), in order, after an API restart, twice. PostgreSQL plans a prepared statement for its values the first five times and only then keeps a general plan; here the plan for the values is the slow one. With `plan_cache_mode = force_generic_plan` set for `lease_app` on that throwaway database the five slow runs were gone (first run 122 ms, then 36 ms). The pool holds up to 10 connections, so after every API start up to 50 requests of each such statement are slow; a city user's lists were not affected. **Cause (2026-12-29, second look): JIT.** The plan for the values has an estimated cost above `jit_above_cost` (100,000): about 113,800 for the administrators' table and 220,200 for the chat list of an administrator. PostgreSQL then compiles 2,139 and 4,154 functions, which took 0.7 to 3.0 s in a statement that otherwise runs in under 0.1 s (`auto_explain` on the throwaway database: "Emission" is nearly all of the time). The general plan costs less than the threshold, so the sixth run is fast. Only an administrator is affected (the table, and the chat list with that user's rights); the read-all reader and a city user are not | **Fixed on `feat/chat-courtesy`** (2026-12-30, Architect's decision): `jit = off` in the server settings of the API's own connection pool (`SERVER_SETTINGS` in `infrastructure/db.py`), not as a role setting, so it is versioned, tested (`test_every_connection_of_the_pool_runs_without_jit`) and the same in every environment; no migration, no role change. Other roles keep the server default. The proposal before the decision was: `ALTER ROLE lease_app SET jit = off`, next to the role's other settings in `docker/postgres/initdb/10-bootstrap.sh` (new databases) and once by hand as the superuser on an existing database (the migration login cannot alter a role). Measured after an API restart, first five runs then the median of the next four, 1,010 contracts and 50,000 passages (48,600 of the vectors are random, written directly, so the search numbers show the effect of the setting, not real search quality): defaults: table 761 to 1,150 ms then 62; chat list 1,639 to 2,757 then 140. `jit = off` alone: table 79 to 266 then 49; chat list 120 to 187 then 127. `plan_cache_mode = force_generic_plan` alone: table 42 to 142 then 45; chat list 109 to 231 then 122. Hybrid search (`POST /api/search`, two queries, three users) was within the noise of the laptop in all three: administrator 290 to 490 ms, reader 240 to 384, city user 115 to 152. Both settings remove the slow runs and neither slows the search; `jit = off` is preferred because it removes the cause only and leaves the planner's choice of plans as it is, while the general plan changes the plan of every statement of the role. Not measured: the target host, real contracts, concurrent users |
| F-147 | Medium | The development store volume belonged to root: its folder (mode 0755) and its 40 PDFs (mode 0600), written 2026-12-22 by the demo corpus run in a plain `python:3.12-slim` container, which runs as root and has no `/store`, so Docker created the volume's folder as root too. The loader and the mover run as uid 10001: the loader could not read a stored file (each pass ended `loader error: PermissionError`, and 40 reprocess jobs of the page-image backfill ended `dead` / `lease_expired`), and the mover could not add a file. No data was lost or changed | **Fixed on `fix/store-ownership`** (2026-12-30). Dev stack: owner of the folder and the 40 files changed to 10001, approved by the lead; nothing else, nothing deleted. Code: the loader and the mover check the store at start and write one line (`loader: the store can be read (N files)` / `… not started: the store cannot be read (reason: …; process uid, store owner uid)`), and end with status 1 before a job or an upload is taken; `register`, the evaluation and the demo corpus refuse to write the store as root or as a user other than its owner. Left open, small: a stored file that turns unreadable while the loader runs still ends the pass without an error class for the job |
| F-148 | Medium | Docker keeps the environment of every container in clear on its disk (`config.v2.json`; checked 2026-12-30 with a marker). Secrets passed as `environment:` values, as `compose.yaml` does and as section 7.2 of the deployment plan reads, would therefore be on the VM's disk, against that section's "nothing is written to disk" | **Fixed** in the deployment package (`feat/deployment-package`): secrets are files in memory, mounted one by one, exported inside the container just before the program starts. Checked: no secret of the test stack in Docker's files of any container, in `docker inspect` or in a log. The development stack is unchanged (synthetic data, generated passwords) |
| F-149 | Low | Section 11 of the deployment plan lets the monitoring count failed jobs, versions needing attention and picture sizes "with the maintenance role", but that login can read no table | **APPROVED by the Architect 2026-12-31:** migration `0039_ingestion_counts.sql` on `feat/deployment-package`: one function with four numbers, three policies and column grants for its definer role; the login still reads no table |
| F-150 | Low | A name that the reverse proxy looks up is asked outside the machine: its network `edge` is not internal, so Docker passes the question on (seen in a capture of port 53, 2026-12-30). The other containers without a way out ask nothing outside | **Fixed** in the deployment package: the proxy has no outside name server; the capture was repeated |
| F-151 | Low | #96 (CodeRabbit): migration 0038 lets `lease_app_rw` write the chat archive directly, although it holds contract-derived data; the rule of F-124 asks for `SECURITY DEFINER` functions | **ACCEPTED by the Architect 2026-12-31** as an exception for the four archive tables: owner-only policies with FORCE, column grants, no `UPDATE` on messages, sources or scope. Residual risk: a user can keep their own conversations longer. The table "Where the implementation refined this document" in `database-security.md` and `.coderabbit.yaml` updated |
| F-152 | Low | In one full test run (2026-12-31, branch `feat/chat-current-contracts`) two hybrid-search tests, `test_t6_the_vector_arm_returns_only_chunks_the_user_may_read` for `reader` and `city_a`, got no result where one was expected. Not seen again in later full runs, nor in 56 runs of that file, 16 of them under constant vacuuming. Cause unknown | **OPEN.** When it happens again: keep the query plan (`EXPLAIN ANALYZE`) and the state of the vector index before anything is rebuilt. No retry in the test or the code (Architect, 2026-12-31) |
