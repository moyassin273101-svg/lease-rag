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
| `docs/security/rbac-authorization.md` | RBAC + contract-level access design |
| `.claude/skills/*/SKILL.md` | Task-specific rules (read the relevant one before working) |

## 3. Current state

| | |
|---|---|
| Phase | **0 — Initialization** (documentation only) |
| Branch | `docs/database-security` — no commits yet; all files untracked |
| Code / DB / schema | None |
| Last prompt executed | **P-02** — apply Architect decisions D-1..D-8 on P-01 findings (2026-12-13), not committed |
| Next prompt | P-03 — to be written by the Architect after reviewing the P-02 report |
| Blocking decisions | OPEN-1, OPEN-2 (block schema); OPEN-11 (blocks sending any contract text anywhere) |

## 4. Decisions

ADRs start with the first real decision in Phase 1; the rows below are not backfilled as ADRs.

| Date | Decision | Status | Where recorded |
|---|---|---|---|
| 2026-12-13 | Stack direction: FastAPI, PostgreSQL, pgvector; vectors stay in PostgreSQL under RLS | Proposed | CLAUDE.md, database-security.md |
| 2026-12-13 | Permission-based RBAC + explicit per-contract grants; deny by default | Proposed | rbac-authorization.md |
| 2026-12-13 | Two question families: clause retrieval vs structured-field queries; LLM never writes SQL | Proposed | architecture-and-build-plan.md §2, §5 |
| 2026-12-13 | Ingestion runs outside the API process; PostgreSQL job table, no extra queue infrastructure | Proposed | architecture-and-build-plan.md §4 |
| 2026-12-13 | Build in 8 phases with entry/exit criteria | Proposed | architecture-and-build-plan.md §8 |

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

### P-02 — Apply Architect decisions on P-01 findings — 2026-12-13
- Branch: `docs/database-security` (no commits; no remote; files unchanged since P-01 before this session).
- Changed files:
  - `docs/architecture/architecture-and-build-plan.md`: §3 diagram + component row (two-stage
    ingestion), §4 rewritten (Stage A parse / Stage B load, job table rules) (D-1); §8 Phase 2
    notebook rule (D-7), Phase 4 exit adds T16/T17; §9 ARCH-1 note, new ARCH-10.
  - `docs/security/database-security.md`: §4 `lease_app_rw`, `lease_ingest_rw`, `lease_ingest`
    rows + `contract_access` read rule (D-1, D-2, D-3); §5.2 per-role policies (D-2); §5.4
    `contract_access` SELECT policy + measured fallback note (D-3); §15 T2, T3, T13 extended,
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
| F-01 | Medium | `lease_ingest` parses untrusted PDFs (OCR, text extraction) in a process that holds DB credentials and may set `app.user_id` to any submitting user. A parser exploit there acts as any user with a job (database-security.md §5.6 limit applies). Proposed: parse in a sandboxed step without DB credentials; the job's user comes only from the job row written by the API from the session | Mitigated in design (P-02); verify in Phase 4 with T16/T17 |
| F-02 | Low | database-security.md §5.2 and the database-security skill say policies are `TO lease_app_rw`; the `lease_ingest_rw` row says policies also name the ingestion role. Needs one consistent statement if the role is adopted | Resolved in design (P-02, D-2); verify in Phase 3 with T3 |
| F-03 | Low | Neither group role is listed with `SELECT` on `contract_access`, which every RLS predicate subquery reads with the invoker's rights (and `contract_access` is itself RLS-protected). Grants and a matching policy must be specified | Resolved in design (P-02, D-3); verify in Phase 3 (T4, T5, T13 as `lease_app`; measure predicate cost) |
| F-04 | Info | Tests T2 and T13 (database-security.md §15) name only `lease_app` / `lease_readonly`; they should cover `lease_ingest` if adopted | Resolved in docs (P-02, D-4); tests not yet implemented |
| F-05 | Low | Stage B must check "page count equals the PDF's page count", but every way to get that count outside Stage A parses the untrusted PDF again, outside the sandbox. Source not specified. Tracked as ARCH-10 | Open — Architect |
