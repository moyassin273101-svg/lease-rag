# HANDOFF — Lease-RAG

The working bridge between the **Architect** (Claude chat, Project "Rent Department Agentic Rag")
and the **Executor** (Claude Code in VS Code, this repository). Read this file first, every session.

## 1. Protocol

1. The Architect writes a numbered prompt (`P-NN`). The project lead pastes it into Claude Code.
2. Claude Code reads `CLAUDE.md`, this file, and the documents the prompt names, then executes
   only the prompt's scope.
3. At the end, Claude Code **updates this file** (§3, §5, §6) and prints its final report.
4. The project lead brings the report back to the Architect, who verifies it and writes the next prompt.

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
| `docs/security/rbac-authorization.md` | RBAC + department-based access design |
| `docs/adr/` | Accepted decisions (ADRs) and the ADR template |
| `.claude/skills/*/SKILL.md` | Task-specific rules (read the relevant one before working) |

## 3. Current state

| | |
|---|---|
| Phase | **1 — Decisions and data reality check** (documentation and spike planning; no schema, migrations, or code) |
| Branch | `docs/phase1-decisions` → PR #1 (open, up to date with `main`, awaiting the Architect's final review). `chore/ci-pipeline` → PR #2 **merged** into `main` with merge commit `94a0069` (2026-12-13; remote branch kept) |
| Remote | `origin` → github.com/moyassin273101-svg/lease-rag (**public** since 2026-12-13, [ADR-0005](docs/adr/0005-public-repository.md)) |
| Commits | `main` = `94a0069` (PR #2 merge; baseline `070d5ac`, `7534755`). `docs/database-security` = `7534755`. PR #1: P-03 five commits, P-04 `fd1ca90`, `43f81b2`, `49d528c`, P-05 `1677c66`, `412bd5c`, `0d4a4d2`, `76cf070`, `3312919`; P-06 `9e74bc7` (merge of `main`), `01aecf4`, `bf534c0` + this HANDOFF commit. PR #2: P-04 `638a530`, `94bf61a`, `863bcba`, `34b0086`; P-05 `e7a3c85`, `0887ecb`, `da2be2d` |
| CI | `.github/workflows/ci.yml` on `main`. **`main`**: run 49095059277 on `94a0069` 7/7 green; CodeQL (python) green. **PR #1**: run 49095242870 on `bf534c0` 7/7 green, CodeQL green, merge state `CLEAN`. python-quality skips as designed. `main` protected: PR + `ci-summary` required (ADR-0005 addendum) |
| Code / DB / schema | None |
| Last prompt executed | **P-06** — PR #2 merged, PR #1 brought up to date with `main`, F-13/F-14 closed, Cost section updated (2026-12-13) |
| Next prompt | P-07 — after the Architect's final review of PR #1 (not merged by Claude Code) |
| Blocking decisions | OPEN-7 (blocks sending any real contract to a hosted service, ADR-0003); OPEN-5, OPEN-14, OPEN-15 (block Phase 3); OPEN-16 (blocks go-live) |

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
| 2026-12-13 | Department-based access; `contract:read_all`; no per-contract or temporary grants (OPEN-2, OPEN-3) | Accepted | [ADR-0002](docs/adr/0002-department-based-access.md) |
| 2026-12-13 | Hosted LLM / embedding / OCR allowed, conditional on written legal confirmation (OPEN-11, OPEN-7) | Accepted | [ADR-0003](docs/adr/0003-hosted-models-with-conditions.md) |
| 2026-12-13 | Mixed PDFs; three-step sandboxed Stage A, page-count cross-check, scratch rules (ARCH-10) | Accepted | [ADR-0004](docs/adr/0004-mixed-pdfs-sandboxed-stage-a.md) |
| 2026-12-13 | Repository made public; safeguards per CLAUDE.md rule 15 | Accepted | [ADR-0005](docs/adr/0005-public-repository.md) |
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
