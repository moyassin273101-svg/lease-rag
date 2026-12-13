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
contracts the asking user is allowed to see.

Success is measured, not felt (see §7): answer accuracy, citation accuracy, correct "I don't know",
and zero cross-user leakage.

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
                                  │ chunks · embeddings · access · chat│
                                  └─────────────────▲──────────────────┘
                                                    │ lease_ingest: Stage B only (separate credentials)
                ┌───────────────────────────────────┴────────────────────────────────────┐
 PDFs ─────────▶│ Stage A — parse (fresh sandbox per document: no DB credentials,        │
                │   no network, non-root, read-only input, resource limits)              │
                │   validate file ─▶ text layer / OCR ─▶ JSON (per-page text, layout,    │
                │   OCR confidence) ─▶ scratch location                                  │
                │ Stage B — load (lease_ingest, acts as the job's submitted_by, RLS on)  │
                │   schema check ─▶ normalize Arabic ─▶ pages ─▶ fields ─▶ chunk ─▶      │
                │   embed ─▶ quality checks                                              │
                └────────────────────────────────────────────────────────────────────────┘
```

Box labels are short forms of the proposed tables in
[database-security.md §5.1](../security/database-security.md#51-protected-tables) (`contract_pages`,
`contract_fields`, `contract_chunks`, `chunk_embeddings`, `contract_access`, `chat_sessions` /
`chat_messages`). The ingestion job table (§4) is not in that list yet **[ARCH-9]**.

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
holds database credentials.

| Stage | Runs as | May reach | Output |
|---|---|---|---|
| **A. Parse** | A fresh, isolated process/container per document: non-root, read-only input, CPU / memory / time / page limits | Nothing: **no database credentials, no network** | Only a JSON document (per-page text, layout info, OCR confidence) written to a scratch location |
| **B. Load** | DB role `lease_ingest` (proposed, see [database-security.md §4](../security/database-security.md#4-database-roles-and-privileges)) | PostgreSQL, under RLS | Pages, fields, chunks, embeddings, `extraction_runs` rows |

**Stage B rules**

- Validates the Stage A output against a strict schema (types, maximum sizes, page count equals
  the PDF's page count) before writing anything. Output that fails is rejected and recorded.
- Never executes or interprets anything from the Stage A output as code or SQL. It is data, written
  through parameterized queries only.
- Sets `app.user_id` (transaction-local) **only** from the job row's `submitted_by`. The role has
  no `BYPASSRLS`, so RLS applies to ingestion too
  ([rbac-authorization.md §10](../security/rbac-authorization.md#10-preventing-idor--bola): a job
  never runs with broader access than the user who started it).

**Job table** (name and columns **[ARCH-9]**)

- `submitted_by` is `NOT NULL` and written by the API from the authenticated session, in the same
  transaction as the document row.
- `lease_ingest` may `UPDATE` only the status/progress columns (column-level grant), never
  `submitted_by`.
- Worker arguments and file content never determine the acting user.
- Queueing: for ~1,000 documents the job table with `FOR UPDATE SKIP LOCKED` is enough. No
  Redis/Celery/Kafka unless a measured need appears.

Bulk re-processing without a single requesting user is open **[ARCH-8]**. Every step writes an
`extraction_runs` record (Stage B records the Stage A outcome); a failed document is visible and
re-runnable, never silently skipped. Stage A → B hand-off details are open **[ARCH-10]**.

| # | Stage | Step | Notes |
|---|---|---|---|
| 1 | A | **Validate file** | Real PDF (magic bytes), size limit, page limit, content hash (de-duplication is checked in Stage B), no encrypted/JS PDFs accepted blindly |
| 2 | A | **Detect text layer vs scanned** | Arabic PDFs are often scanned images or have broken text order (RTL, ligatures, presentation forms). Decided per page, not per file **[ARCH-1]** |
| 3 | A | **Extract text / OCR** | Local tools only unless **[OPEN-11]** allows otherwise. Candidates are evaluated in the Phase 1 spike, not chosen in advance |
| 4 | B | **Validate Stage A output** | Strict schema check (above). Failure → job failed and recorded, nothing loaded |
| 5 | B | **Normalize Arabic** | Unicode NFKC, presentation forms → base letters, remove tatweel and (for search copy) diacritics, unify alef/hamza variants, ya/alef maqsura, ta marbuta for matching, Arabic-Indic ↔ Western digits, Hijri and Gregorian dates both kept. Store **original** and **normalized** text separately |
| 6 | B | **Store pages** | One row per page with page number — the unit of citation |
| 7 | B | **Extract structured fields** | Rule-based first (regex on normalized text for dates, amounts, IDs), LLM-assisted only if approved **[OPEN-11]**. Each value stores page + offsets + confidence; low confidence → human review queue |
| 8 | B | **Chunk** | Clause-aware (split on Arabic clause headings such as "البند", "المادة", numbered items), with size cap and small overlap. Each chunk keeps `contract_id`, page range, offsets |
| 9 | B | **Embed** | Multilingual model with strong Arabic support, chosen by the Phase 1/5 evaluation **[OPEN-11]**, **[ARCH-2]**. Model name + version stored per embedding row |
| 10 | B | **Quality gate** | Per-document metrics: empty pages, OCR confidence, % Arabic characters, fields found. Below threshold → flagged, not indexed for chat |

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
├─ migrations/        # created only after OPEN-1 / OPEN-2
├─ tests/ (unit/, integration/, security/, evaluation/)
└─ tooling: pyproject.toml, pre-commit config, Dockerfile, compose (local only)
```

Dependency direction: `api → services → domain`; `services → infrastructure` through interfaces.
LLM and embedding providers sit behind an interface so local vs hosted can change without touching
services **[OPEN-11]**.

## 7. Evaluation (built early, run on every change)

| Asset | Content | Owner |
|---|---|---|
| Golden set | 100–200 real questions with expected answer + contract + page, both families, plus unanswerable questions | Rent department + project lead **[ARCH-5]** |
| Retrieval metrics | Recall@k, MRR on the golden set | Automated |
| Answer metrics | Correctness, citation accuracy, correct refusal rate | Automated check + human spot review |
| Security set | Cross-user questions that must return nothing; prompt-injection text planted in a test contract | Automated, blocks merge |
| Extraction metrics | Field precision/recall on a hand-labelled sample | Automated |

Test data: synthetic or anonymized contracts in the repository; real contracts never committed.

## 8. Build plan

Each phase ends with a Claude Code report and an independent check (tests, scanners, diff review).
A phase starts only when its entry condition holds.

| Phase | Content | Entry condition | Exit criteria |
|---|---|---|---|
| **0. Initialization** *(current)* | Security docs, skills, architecture, handoff | — | Docs reviewed, committed on a docs branch |
| **1. Decisions + data reality check** | Answer OPEN-1, 2, 3, 5, 6, 7, 8, 11, 14, 15; local spike on 10–20 approved sample PDFs: scanned vs text, extraction/OCR quality, Arabic normalization issues | Project lead approves sample + confirms data may be processed locally | Spike report with measured numbers; ARCH-1, ARCH-2 decided; CLAUDE.md phase updated |
| **2. Repository skeleton + DevSecOps** | `pyproject`, layout §6, typed config, health endpoint, pre-commit, Gitleaks, Semgrep, Ruff, mypy, pytest, Trivy, CI. Notebooks stay git-ignored; if they are ever needed, output stripping is enforced by a pre-commit hook before they may be un-ignored | Phase 1 done; dependency list approved | CI green; scanners run locally and in CI; no secrets |
| **3. Database + authorization** | Roles, schema, RLS, `authz` functions, migrations, auth integration | OPEN-1, OPEN-2, OPEN-3, OPEN-5, OPEN-14, OPEN-15 answered | RLS + IDOR + escalation tests pass; security review signed |
| **4. Ingestion** | Pipeline §4 end-to-end on sample, quality gate, job table | Phase 3 done | Sample ingested with lineage; failures visible; extraction metrics recorded; tests T16, T17 pass |
| **5. Retrieval + evaluation harness** | Hybrid search, golden set, metrics, model comparison | Golden set v1 exists | Recall@k target agreed and met |
| **6. Agent + chat API** | Tools §5, cited answers, refusal, chat history per OPEN-4 | Phase 5 targets met; OPEN-4 answered | Answer/citation targets met; security set 100% pass |
| **7. Hardening + release prep** | ZAP, Schemathesis, rate limits, audit, backups, runbooks, load test | Phase 6 done; OPEN-10, OPEN-12, OPEN-13 answered | No open Critical/High; restore tested; go-live checklist signed |

## 9. Architecture decisions (open)

| ID | Question | Decided in |
|---|---|---|
| ARCH-1 | Text extraction and OCR approach for Arabic (which local tools; per-page fallback rules). Stage A has no network (§4), so a hosted OCR service would need a design change | Phase 1 spike |
| ARCH-2 | Embedding model and dimension, chosen within the limit set by OPEN-11 (whether contract text may leave the network) | Phase 1 shortlist, Phase 5 measurement |
| ARCH-3 | Structured field list and validation rules for Family B questions | Phase 1, with the rent department (depends on OPEN-6) |
| ARCH-4 | LLM for answering and its hosting (local vs hosted, data residency per OPEN-7/11) | Phase 1 |
| ARCH-5 | Who builds and owns the golden question set | Phase 1 |
| ARCH-6 | Frontend: internal web UI, existing portal integration, or API only | Before Phase 6 |
| ARCH-7 | Agent topology: stay with one bounded tool-calling agent, or add more agents / a framework (default: one agent) | Phase 5–6, only on evaluation evidence |
| ARCH-8 | How bulk re-processing (re-OCR, re-chunk, re-embed after a model change) runs under RLS when no single requesting user exists | Before Phase 4 (depends on OPEN-3) |
| ARCH-9 | Ingestion job table: name, columns, and its place in the protected-table set of [database-security.md §5.1](../security/database-security.md#51-protected-tables) (it references contracts and file names, so the security docs' RLS rule applies) | Phase 3, with the schema |
| ARCH-10 | Stage A → B hand-off (§4): where Stage B gets a trusted PDF page count without parsing the PDF outside the sandbox; scratch location, who can read it, and when Stage A output is deleted (it is contract text, Confidential) | Before Phase 4 |

Decisions, once made, are recorded as ADRs in `docs/adr/` and reflected in HANDOFF.md.
