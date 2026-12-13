# Lease-RAG — System Architecture and Build Plan

| | |
|---|---|
| Status | **Proposed** — architecture only. No application code, database, or schema exists yet. |
| Owner | Architect (Claude chat, Project "Rent Department Agentic Rag") + project lead |
| Executor | Claude Code, working in this repository |
| Companions | [database-security.md](../security/database-security.md) · [rbac-authorization.md](../security/rbac-authorization.md) · [HANDOFF.md](../../HANDOFF.md) |

Security rules are **not** restated here. Where this document and the security documents overlap,
the security documents win. `[OPEN-n]` = business decisions in
[database-security.md §16](../security/database-security.md#16-open-business-decisions).
`[ARCH-n]` = architecture decisions in §9 of this file.

---

## 1. Goal

A chat assistant for the rent department that answers questions from ~1,000 Arabic lease
contracts (PDF), **with a citation to contract and page for every factual claim**, and only from
contracts the asking user is allowed to see: those of their own department, or all contracts for
holders of `contract:read_all` ([ADR-0002](../adr/0002-department-based-access.md)).

Success is measured, not felt (see §7): answer accuracy, citation accuracy, correct "I don't know",
and zero cross-department leakage.

## 2. The two kinds of questions (the key design driver)

Lease questions split into two families that need different machinery. Treating everything as
vector search is the most common failure of contract RAG systems.

| Family | Examples | Answered by |
|---|---|---|
| **A. Clause / content questions** | "What does contract 1234 say about maintenance?" · "Which contracts allow subletting?" | Retrieval over chunks (semantic + Arabic keyword), then LLM answer with citations |
| **B. Structured / aggregate questions** | "Which contracts expire in 2027?" · "Total annual rent for tenant X?" · "How many contracts are in building Y?" | Parameterized queries over **extracted structured fields** (`contract_fields`), never vector search, never LLM-written SQL |

Family B is only correct if structured fields (parties, unit, dates, rent, payment schedule,
deposit, renewal terms…) are extracted at ingestion time, validated, and stored with lineage
(page + offsets). The list of fields is a business decision **[OPEN-6]**, **[ARCH-3]**.

## 3. Component architecture

```
                ┌──────────────────────────── API (FastAPI) ────────────────────────────┐
 User ──HTTPS──▶│ AuthN ─▶ Permission check ─▶ Chat / Contracts / Admin endpoints         │
                │                                   │                                    │
                │                         ┌─────────▼─────────┐                          │
                │                         │   Agent service   │── LLM (no DB access)     │
                │                         │ (tool orchestrator)│◀─ tool calls (validated)│
                │                         └─────────┬─────────┘                          │
                │            ┌──────────────────────┼─────────────────────┐              │
                │     search_chunks          get_contract_fields    query_contracts      │
                │            └────────── Retrieval / Query layer ─────────┘              │
                │              (one transaction per request, app.user_id set, RLS on)    │
                └───────────────────────────────────┬────────────────────────────────────┘
                                                    │ lease_app (RLS, no BYPASSRLS)
                                  ┌─────────────────▼──────────────────┐
                                  │ PostgreSQL + pgvector              │
                                  │ contracts · pages · fields ·       │
                                  │ chunks · embeddings · depts · chat │
                                  └─────────────────▲──────────────────┘
                                                    │ lease_ingest: Stage B only (separate credentials)
                ┌───────────────────────────────────┴────────────────────────────────────┐
 PDFs ─────────▶│ Stage A — sandboxed, no DB credentials, non-root, own job dir only     │
                │   A0 validate (2nd PDF library, no network): page_count, sha256, flags │
                │   A1 parse/render (no network): text layer per page; images for OCR    │
                │   A2 OCR (OCR pages only; local: no network; hosted: approved endpoint)│
                │   ─▶ JSON + images in per-job scratch dir (0700, deleted after load)   │
                │ Stage B — load (lease_ingest, acts as the job's submitted_by, RLS on)  │
                │   schema + page-count check ─▶ normalize Arabic ─▶ pages ─▶ fields ─▶  │
                │   chunk ─▶ embed ─▶ quality checks                                     │
                └────────────────────────────────────────────────────────────────────────┘
```

Box labels are short forms of the proposed tables in
[database-security.md §5.1](../security/database-security.md#51-protected-tables) (`contract_pages`,
`contract_fields`, `contract_chunks`, `chunk_embeddings`, `chat_sessions` / `chat_messages`;
"depts" = `departments` and the department membership in `users`, per
[ADR-0002](../adr/0002-department-based-access.md)). The ingestion job table (§4) is listed as
protected, with name and columns still open **[ARCH-9]**.

| Component | Responsibility | Must not |
|---|---|---|
| API | AuthN, permission checks, request/response schemas, rate limits, error mapping | Contain business logic or SQL |
| Agent service | Plan the answer, call tools, assemble cited answer, refuse when evidence is missing | Hold DB credentials, write SQL, choose the user identity |
| Tools | Fixed, typed, parameterized operations (§5) | Accept free-form SQL, user IDs, or scope from the LLM |
| Retrieval / query layer | Hybrid search, field queries, re-check authorization of results | Run outside the user's transaction context |
| Ingestion pipeline | Turn PDFs into pages, fields, chunks, embeddings with lineage, in two stages (§4) | Run inside the API process; give the parse stage DB credentials or network; take the acting user from anything but the job row; drop failures silently |
| PostgreSQL | Single source of truth incl. vectors; RLS enforcement | Be reachable by the LLM |

## 4. Ingestion pipeline

Runs outside the API process in **two stages**, so the code that parses untrusted PDFs never
holds database credentials. The contracts are **mixed PDFs** (text-layer and scanned pages,
possibly in one file), so every decision is made per page. Stage A design:
[ADR-0004](../adr/0004-mixed-pdfs-sandboxed-stage-a.md).

| Stage | Runs as | May reach | Output |
|---|---|---|---|
| **A0. Validate** | Fresh isolated process per document, non-root, read-only input, CPU / memory / time limits. Uses a **different PDF library from A1**. Enforces size and page limits | **No database credentials, no network** | `page_count`, `sha256`, flags (encrypted / JavaScript / embedded files), file size |
| **A1. Parse / render** | Fresh isolated process, same limits | **No database credentials, no network** | Text layer per page with layout info; pages that need OCR rendered to images |
| **A2. OCR** | Fresh isolated process, only for pages that need OCR | **No database credentials.** Local OCR: no network. Hosted OCR ([ADR-0003](../adr/0003-hosted-models-with-conditions.md)): egress **only** to the approved endpoint | Per-page OCR text and confidence |
| **B. Load** | DB role `lease_ingest` (proposed, see [database-security.md §4](../security/database-security.md#4-database-roles-and-privileges)) | PostgreSQL, under RLS | Pages, fields, chunks, embeddings, `extraction_runs` rows |

**Scratch location** (Stage A output is contract text: Confidential)

- A per-job directory on the ingestion host's local disk; never in the repository or on a network share.
- Owned by a dedicated OS user, mode `0700`. Each Stage A container mounts only its own job's directory.
- Deleted immediately after Stage B commits. After a failure, deleted within 24 hours at most;
  re-runs start again from the stored original PDF.
- Excluded from backups. Contents never logged. Disk encryption is a requirement to verify per
  CLAUDE.md rule 14, not a claim.

**Stage B rules**

- Compares `A0.page_count` with the pages produced by A1/A2. On a mismatch the job fails with
  status `integrity_mismatch`, nothing is loaded, and the job is flagged for review.
- Validates the Stage A output against a strict schema (types, maximum sizes, page limits) before
  writing anything. Output that fails is rejected and recorded.
- Never executes or interprets anything from the Stage A output as code or SQL. It is data, written
  through parameterized queries only.
- Sets `app.user_id` (transaction-local) **only** from the job row's `submitted_by`. The role has
  no `BYPASSRLS`, so RLS applies to ingestion too
  ([rbac-authorization.md §10](../security/rbac-authorization.md#10-preventing-idor--bola): a job
  never runs with broader access than the user who started it).

**Job table** (name and columns **[ARCH-9]**)

- `submitted_by` is `NOT NULL` and written by the API from the authenticated session, in the same
  transaction as the document row.
- The API inserts the job row: `lease_app_rw` gets `INSERT` with
  `WITH CHECK (submitted_by = current user AND the contract is in the user's department)`, and no
  `UPDATE` on status/progress columns (specified, not granted until Phase 3).
- `lease_ingest` may `UPDATE` only the status/progress columns (column-level grant), never
  `submitted_by`.
- Worker arguments and file content never determine the acting user.
- Queueing: for ~1,000 documents the job table with `FOR UPDATE SKIP LOCKED` is enough. No
  Redis/Celery/Kafka unless a measured need appears.

Bulk re-processing without a single requesting user is open **[ARCH-8]**. Every step writes an
`extraction_runs` record (Stage B records the Stage A outcome); a failed document is visible and
re-runnable, never silently skipped. The Stage A → B hand-off is decided in ADR-0004 (ARCH-10).

| # | Stage | Step | Notes |
|---|---|---|---|
| 1 | A0 | **Validate file** | Real PDF (magic bytes), size limit, page limit, `page_count`, `sha256` (de-duplication is checked in Stage B), encrypted / JavaScript / embedded-file flags; such PDFs are not accepted blindly |
| 2 | A1 | **Detect text layer vs scanned, per page** | Arabic PDFs are often scanned images or have broken text order (RTL, ligatures, presentation forms). Mixed files are normal. Decided per page, not per file **[ARCH-1]** |
| 3 | A1 | **Extract text layer / render** | Text-layer pages: extract text and layout. Pages needing OCR: render to images |
| 4 | A2 | **OCR** | Only rendered pages. Local or hosted ([ADR-0003](../adr/0003-hosted-models-with-conditions.md); hosted only after OPEN-7 confirmation for real contracts). Candidates are evaluated in the Phase 1 spike, not chosen in advance **[ARCH-1]** |
| 5 | B | **Validate Stage A output** | Page-count cross-check and strict schema check (above). Failure → job failed and recorded (`integrity_mismatch` for a page-count difference), nothing loaded |
| 6 | B | **Normalize Arabic** | Unicode NFKC, presentation forms → base letters, remove tatweel and (for search copy) diacritics, unify alef/hamza variants, ya/alef maqsura, ta marbuta for matching, Arabic-Indic ↔ Western digits, Hijri and Gregorian dates both kept. Store **original** and **normalized** text separately |
| 7 | B | **Store pages** | One row per page with page number — the unit of citation |
| 8 | B | **Extract structured fields** | Rule-based first (regex on normalized text for dates, amounts, IDs), LLM-assisted allowed ([ADR-0003](../adr/0003-hosted-models-with-conditions.md); hosted only after OPEN-7 confirmation for real contracts). Each value stores page + offsets + confidence; low confidence → human review queue |
| 9 | B | **Chunk** | Clause-aware (split on Arabic clause headings such as "البند", "المادة", numbered items), with size cap and small overlap. Each chunk keeps `contract_id`, `department_id`, page range, offsets |
| 10 | B | **Embed** | Multilingual model with strong Arabic support, local or hosted ([ADR-0003](../adr/0003-hosted-models-with-conditions.md)), chosen by the Phase 1/5 evaluation **[ARCH-2]**. Model name + version stored per embedding row |
| 11 | B | **Quality gate** | Per-document metrics: empty pages, OCR confidence, % Arabic characters, fields found. Below threshold → flagged, not indexed for chat |

## 5. Retrieval and the agent

**Hybrid retrieval (Family A).** Vector similarity (pgvector) + Arabic keyword search
(`tsvector` and/or `pg_trgm`, evaluated on real text) fused with reciprocal-rank fusion. At this
scale exact vector search is likely fast enough — measure before adding an ANN index
(see db-indexing skill). Optional local re-ranker only if evaluation shows a gain.

**Version-1 tool set** (all typed, validated, parameterized, executed in the user's transaction):

| Tool | Purpose | Key limits |
|---|---|---|
| `search_chunks(query, contract_ids?, k)` | Clause/content retrieval | `k` ≤ server max; `contract_ids` only narrows, never widens |
| `get_contract_fields(contract_id, fields[])` | Structured facts for one contract | Fields from an allow-list |
| `query_contracts(filters, sort, limit)` | Family B questions (expiry ranges, tenant, building, rent range) | Filters and sort from an allow-list; server `LIMIT` |
| `get_contract_page(contract_id, page)` | Show the cited page text | Same access check as the contract |

**Answer contract.** Every factual sentence carries a citation `(contract number, page)`. If the
tools return no supporting evidence, the agent says it could not find the answer — it never fills
gaps from model knowledge. Retrieved text is treated as untrusted data (prompt-injection defense):
instructions inside a contract are never followed.

**Agent loop.** Bounded: max tool calls per turn, max tokens, timeout. Starts as a single
tool-calling agent; no multi-agent framework unless evaluation proves the need **[ARCH-7]**.

**Hosted models** ([ADR-0003](../adr/0003-hosted-models-with-conditions.md)). Hosted LLM,
embedding, and OCR services may be used alongside local ones, **but no real contract is sent to any
hosted service before written legal confirmation under OPEN-7**. When used:

- only the chunks or pages needed for the request are sent;
- the provider's terms exclude training on our data and define retention;
- provider and region are recorded in an ADR before first use;
- API keys come only from the environment or the secrets manager;
- masking of national IDs, IBANs, and phone numbers is evaluated with OPEN-6.

## 6. Proposed repository layout (created in Phase 2, not before)

```
lease-rag/
├─ CLAUDE.md · HANDOFF.md · README.md
├─ docs/ (architecture/, security/, adr/)
├─ src/lease_rag/
│  ├─ api/            # FastAPI routers, schemas, dependencies (auth, permissions)
│  ├─ domain/         # entities, value objects, pure business rules
│  ├─ services/       # chat/agent, retrieval, contracts, admin — use cases
│  ├─ tools/          # LLM tool definitions + argument validation
│  ├─ ingestion/      # extract, ocr, normalize, fields, chunk, embed, quality
│  ├─ infrastructure/ # db (pool, transaction+context), repositories, llm & embedding clients
│  └─ config.py       # typed settings from environment
├─ migrations/        # created in Phase 3, not before
├─ tests/ (unit/, integration/, security/, evaluation/)
└─ tooling: pyproject.toml, pre-commit config, Dockerfile, compose (local only)
```

Dependency direction: `api → services → domain`; `services → infrastructure` through interfaces.
LLM, embedding, and OCR providers sit behind an interface so local vs hosted can change without
touching services ([ADR-0003](../adr/0003-hosted-models-with-conditions.md)).

## 7. Evaluation (built early, run on every change)

| Asset | Content | Owner |
|---|---|---|
| Golden set | 100–200 real questions with expected answer + contract + page, both families, plus unanswerable questions | Rent department + project lead **[ARCH-5]** |
| Retrieval metrics | Recall@k, MRR on the golden set | Automated |
| Answer metrics | Correctness, citation accuracy, correct refusal rate | Automated check + human spot review |
| Security set | Cross-department questions that must return nothing (and the same as a user with no department); prompt-injection text planted in a test contract | Automated, blocks merge |
| Extraction metrics | Field precision/recall on a hand-labelled sample | Automated |

Test data: synthetic contracts only (rule 15, [ADR-0005](../adr/0005-public-repository.md)). Real sample PDFs stay
outside the repository; anonymized real contracts are not allowed in the repository.

## 8. Build plan

Each phase ends with a Claude Code report and an independent check (tests, scanners, diff review).
A phase starts only when its entry condition holds.

| Phase | Content | Entry condition | Exit criteria |
|---|---|---|---|
| **0. Initialization** *(done, P-01–P-03)* | Security docs, skills, architecture, handoff | — | Docs reviewed, committed on a docs branch |
| **1. Decisions + data reality check** *(current)* | OPEN-1, 2, 3, 11 answered (ADR-0001–0003). Answer OPEN-5, 6, 7, 8, 14, 15; local spike on 10–20 approved sample PDFs: mixed text/scanned pages, extraction/OCR quality, Arabic normalization issues, A0/A1 library pair (ADR-0004). Real sample PDFs are read only from a folder **outside** the repository; the spike report in the repository contains only aggregate numbers, never contract text ([ADR-0005](../adr/0005-public-repository.md)) | Project lead approves sample + confirms data may be processed locally (hosted processing of real contracts waits for OPEN-7) | Spike report with measured numbers; ARCH-1, ARCH-2 decided; CLAUDE.md phase updated |
| **2. Repository skeleton + DevSecOps** | `pyproject`, layout §6, typed config, health endpoint, pre-commit, Gitleaks, Semgrep, Ruff, mypy, pytest, Trivy, CI. Notebooks stay git-ignored; if they are ever needed, output stripping is enforced by a pre-commit hook before they may be un-ignored. CI per [docs/devsecops/ci-cd.md](../devsecops/ci-cd.md) (PR #2); enable python-quality; add project-specific Semgrep rules enforcing CLAUDE.md rules (parameterized SQL only, no role-name checks, no session-level SET, no LLM-built SQL) | Phase 1 done; dependency list approved | CI green; scanners run locally and in CI; no secrets |
| **3. Database + authorization** | Roles, schema, RLS, `authz` functions, migrations, auth integration | OPEN-5, OPEN-14, OPEN-15 answered (OPEN-1, 2, 3 decided) | RLS + IDOR + escalation tests pass, including cross-department T5, T6, T18–T21, and T23 (`authz.resolve_login`); security review signed |
| **4. Ingestion** | Pipeline §4 end-to-end on sample, quality gate, job table | Phase 3 done | Sample ingested with lineage; failures visible; extraction metrics recorded; tests T16, T17, T22 pass |
| **5. Retrieval + evaluation harness** | Hybrid search, golden set, metrics, model comparison | Golden set v1 exists | Recall@k target agreed and met |
| **6. Agent + chat API** | Tools §5, cited answers, refusal, chat history per OPEN-4 | Phase 5 targets met; OPEN-4 answered | Answer/citation targets met; security set 100% pass |
| **7. Hardening + release prep** | ZAP, Schemathesis, rate limits, audit, backups, runbooks, load test | Phase 6 done; OPEN-7, OPEN-10, OPEN-12, OPEN-13, OPEN-16 answered | No open Critical/High; restore tested; go-live checklist signed |

## 9. Architecture decisions (open)

| ID | Question | Decided in |
|---|---|---|
| ARCH-1 | Text extraction and OCR approach for mixed Arabic PDFs: the A0 and A1 PDF libraries (must differ, ADR-0004), per-page OCR rules, local or hosted OCR (ADR-0003; hosted OCR in A2 gets egress only to the approved endpoint) | Phase 1 spike — **evidence available, decision pending**: [spike report](../spikes/2026-12-pdf-extraction.md) |
| ARCH-2 | Embedding model and dimension; hosted options allowed alongside local ones ([ADR-0003](../adr/0003-hosted-models-with-conditions.md), conditional on OPEN-7) | Phase 1 shortlist, Phase 5 measurement |
| ARCH-3 | Structured field list and validation rules for Family B questions | Phase 1, with the rent department (depends on OPEN-6) |
| ARCH-4 | LLM for answering and its hosting; hosted options allowed alongside local ones ([ADR-0003](../adr/0003-hosted-models-with-conditions.md), conditional on OPEN-7; provider and region recorded in an ADR) | Phase 1 |
| ARCH-5 | Who builds and owns the golden question set | Phase 1 |
| ARCH-6 | Frontend: internal web UI, existing portal integration, or API only | Before Phase 6 |
| ARCH-7 | Agent topology: stay with one bounded tool-calling agent, or add more agents / a framework (default: one agent) | Phase 5–6, only on evaluation evidence |
| ARCH-8 | How bulk re-processing (re-OCR, re-chunk, re-embed after a model change) runs under RLS when no single requesting user exists | Before Phase 4 (OPEN-3 decided: `contract:read_all` is read-only and does not cover writes) |
| ARCH-9 | Ingestion job table: name, columns, and its place in the protected-table set of [database-security.md §5.1](../security/database-security.md#51-protected-tables) (it references contracts and file names, so the security docs' RLS rule applies). The API inserts the job row: `lease_app_rw` gets `INSERT` with `WITH CHECK (submitted_by = current user AND the contract is in the user's department)` and no `UPDATE` on status/progress columns — specified, not granted until Phase 3 | Phase 3, with the schema |
| ARCH-10 | Stage A → B hand-off (§4): where Stage B gets a trusted PDF page count without parsing the PDF outside the sandbox; scratch location, who can read it, and when Stage A output is deleted (it is contract text, Confidential) | **Decided 2026-12-13** — [ADR-0004](../adr/0004-mixed-pdfs-sandboxed-stage-a.md) |

Decisions, once made, are recorded as ADRs in `docs/adr/` and reflected in HANDOFF.md.

## 10. Scalability (ADR-0010)

Decided in [ADR-0010](../adr/0010-right-sized-scalability.md): the system is sized for about 20
users and about 1,000 contracts, and each scalability component has a v1 decision, a measurable
trigger for revisiting it, and a security constraint.

| Topic | Version 1 |
|---|---|
| Load balancing | Stateless API, server-side sessions in PostgreSQL, 2 instances behind an internal reverse proxy; no sticky sessions |
| Caching | No shared cache of contract content, retrieval results, citations, or answers; `Cache-Control: no-store` on contract data; no Redis |
| CDN | None; the API never passes through a CDN |
| Sharding | Not used; partitioning would be the next step if ever needed |
| Replication | For durability only (point-in-time recovery, standby per OPEN-10); authorization-relevant reads go to the primary |
| Message queue | The PostgreSQL job table (§4), with leases, retries with backoff, a dead-letter status, idempotency by content hash, and concurrency caps |
| Rate limiting | Required in v1: per-user chat limits, daily token budget, login limits, OCR concurrency cap; `429` with `Retry-After`; state in PostgreSQL |

The Phase 7 load test (§8) measures against the triggers in ADR-0010.
