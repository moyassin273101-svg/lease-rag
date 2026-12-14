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
contracts the asking user is allowed to see: those whose property city is one of the cities
granted to the user, or all contracts for holders of `contract:read_all`
([ADR-0008](../adr/0008-city-based-access.md)).

Success is measured, not felt (see §7): answer accuracy, citation accuracy, correct "I don't know",
and zero cross-city leakage.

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

**History questions** ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)). A renewal is a new
contract (new contract number) linked to its predecessor, so "what was the rent before the
renewal?" or "how many times was this lease renewed?" is a Family B question along the renewal
chain. By default both families answer from **active** contracts; history is an explicit mode (§5).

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
                                  │ chunks · embeddings · cities, chat │
                                  └─────────────────▲──────────────────┘
                                                    │ lease_ingest: Stage B only (separate credentials)
                ┌───────────────────────────────────┴────────────────────────────────────┐
 Sync ─────────▶│ Stage A — sandboxed, no DB credentials, non-root, own job dir only     │
                │   A0 validate (2nd PDF library, no network): page_count, sha256, flags │
                │   A1 parse/render (no network): text layer per page; images for OCR    │
                │   A2 OCR (OCR pages only; local: no network; hosted: approved endpoint)│
                │   ─▶ JSON + images in per-job scratch dir (0700, deleted after load)   │
                │ Stage B — load (lease_ingest, acts as the service principal, RLS on)   │
                │   schema + page-count check ─▶ normalize Arabic ─▶ pages ─▶ fields ─▶  │
                │   chunk ─▶ embed ─▶ quality checks                                     │
                └────────────────────────────────────────────────────────────────────────┘
```

Box labels are short forms of the proposed tables in
[database-security.md §5.1](../security/database-security.md#51-protected-tables) (`contract_pages`,
`contract_fields`, `contract_chunks`, `chunk_embeddings`, `chat_sessions` / `chat_messages`;
"cities" = `cities` and the city grants in `user_cities`, per
[ADR-0008](../adr/0008-city-based-access.md)). "Sync" = the folder sync that fetches PDFs through
Microsoft Graph ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)). The ingestion job table (§4) is listed as
protected, with name and columns still open **[ARCH-9]**.

| Component | Responsibility | Must not |
|---|---|---|
| API | AuthN, permission checks, request/response schemas, rate limits, error mapping | Contain business logic or SQL |
| Agent service | Plan the answer, call tools, assemble cited answer, refuse when evidence is missing | Hold DB credentials, write SQL, choose the user identity |
| Tools | Fixed, typed, parameterized operations (§5) | Accept free-form SQL, user IDs, or scope from the LLM |
| Retrieval / query layer | Hybrid search, field queries, re-check authorization of results | Run outside the user's transaction context |
| Folder sync (fetcher) | Fetch new and changed PDFs from the one configured library through Microsoft Graph and hand each to `ingest.enqueue_document` (§4) | Read or write any table; reach anything but Microsoft Graph and the database; write to or delete from the source; derive a city from a path |
| Ingestion pipeline | Turn PDFs into pages, fields, chunks, embeddings with lineage, in two stages (§4) | Run inside the API process; give the parse stage DB credentials or network; take the acting user from anything but the job row; drop failures silently |
| PostgreSQL | Single source of truth incl. vectors; RLS enforcement | Be reachable by the LLM |

## 4. Ingestion pipeline

**Source: folder sync** ([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)). Version 1 takes
contracts from **one** document library or folder through Microsoft Graph delta queries
(location **[OPEN-17]**; SharePoint recommended; never the local sync client). The Azure
application has `Sites.Selected` with **read** on that one site or library and a certificate
credential from the secrets manager (**[OPEN-18]**, **[OPEN-12]**). The system never writes to or
deletes from the source. There is no per-user upload in version 1.

The sync is **two processes** (decided P-09):

| Process | Holds | May reach | Database rights |
|---|---|---|---|
| **Fetcher** | The Graph certificate | Microsoft Graph endpoints only, plus the database | Role `lease_fetch`: may only `EXECUTE` `ingest.enqueue_document(...)`, which records the document reference and provenance and opens a job. No table access |
| **Loader** (Stage B) | `lease_ingest` database credentials | The database and the local Stage A scratch directory. **No Graph credential, no internet egress** | Job-scoped RLS branch (below) |

| Event in the source | Action |
|---|---|
| File added | Contract (in the reserved `UNASSIGNED` city), document reference, and job created by `ingest.enqueue_document`; provenance stored (source item id, eTag, path, last-modified time and by, SHA-256) |
| Content hash already known | Ignored, logged |
| Content of a known item changed | Job opened: new document version under the same contract, old version kept, contract flagged ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)) |
| Moved or renamed | Job opened: metadata updated only; a city is never derived from a path |
| Deleted | Job opened: contract flagged `source_missing`, admin notified; **no data is deleted** |
| Outside the configured folder | Ignored |

The loader acts as a **service principal** (for example `svc_sync`) holding only ingestion
permissions (for example `contract:ingest`), never `contract:read_all`, never chat tables. Its
RLS branch is **job-scoped**: it may read and write a contract's rows only while an open ingestion
job, claimed by the worker, exists for that contract. No job, no access
([database-security.md §5.4](../security/database-security.md#54-policy-shape)). A job is opened
by a sync event (new file, new content version, rename, `source_missing`) or by an admin through
`authz.request_reprocess(contract_id, reason)` (audited); bulk re-processing after a model change
is an admin-requested batch of jobs. A job keeps running if its contract is assigned or moved
meanwhile; derived rows follow through the composite foreign key cascade. Anyone who can
write to the source folder can insert a document; that risk and its controls are R19 in
[database-security.md §17](../security/database-security.md#17-risks-identified) (**[OPEN-19]**).

**A contract becomes visible to a city's users only after an admin has confirmed its city** (step
12 below, [ADR-0008](../adr/0008-city-based-access.md)).

The pipeline runs outside the API process in **two stages**, so the code that parses untrusted PDFs never
holds database credentials. The contracts are **mixed PDFs** (text-layer and scanned pages,
possibly in one file), so every decision is made per page. Stage A design:
[ADR-0004](../adr/0004-mixed-pdfs-sandboxed-stage-a.md).

| Stage | Runs as | May reach | Output |
|---|---|---|---|
| **A0. Validate** | Fresh isolated process per document, non-root, read-only input, CPU / memory / time limits. Uses **pypdf**, a different PDF library from A1 ([ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md)). Enforces size and page limits | **No database credentials, no network** | `page_count`, `sha256`, flags (encrypted / JavaScript / embedded files), file size |
| **A1. Parse / render** | Fresh isolated process, same limits. **pypdfium2** for page count, per-page classification, and rendering; **pdfminer.six** text layer followed by the reading-order repair for text-layer pages (ADR-0009) | **No database credentials, no network** | Repaired text layer per page, with the result of the reading-order gate; pages that need OCR rendered to images at 300 dpi |
| **A2. OCR** | Fresh isolated process, only for pages that need OCR. Tesseract, fast models, `ara+eng`, page-segmentation mode 4, run locally (ADR-0009) | **No database credentials.** Local OCR: no network. Hosted OCR (not part of the ADR-0009 decision) ([ADR-0003](../adr/0003-hosted-models-with-conditions.md)): egress **only** to the approved endpoint | Per-page OCR text and confidence |
| **B. Load** | DB role `lease_ingest` (proposed, see [database-security.md §4](../security/database-security.md#4-database-roles-and-privileges)); no Graph credential | PostgreSQL, under RLS (job-scoped). No internet egress | Pages, fields, chunks, embeddings, `extraction_runs` rows |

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
- Acts as the service principal and touches only the contract of the job it has claimed. The role
  has no `BYPASSRLS`, so RLS applies to ingestion too: the job-scoped branch gives access to that
  contract and to nothing else
  ([rbac-authorization.md §10](../security/rbac-authorization.md#10-preventing-idor--bola)).

**Job table** (name and columns **[ARCH-9]**)

- Job rows are created only by `ingest.enqueue_document` (sync events) and
  `authz.request_reprocess` (an admin holding, for example, `contract:reprocess`). `submitted_by`
  is `NOT NULL` and records who asked: the service principal for sync events, the admin for a
  re-run. It is a record, not the source of the loader's access: the loader always acts as the service
  principal (confirmed P-10).
- `lease_app_rw` and `lease_ingest_rw` have no `INSERT` on the job table.
- `lease_ingest` may `UPDATE` only the claim/status/progress columns (column-level grant), never
  `submitted_by` or `contract_id`.
- Worker arguments and file content never determine the acting user.
- Queueing: for ~1,000 documents the job table with `FOR UPDATE SKIP LOCKED` is enough. No
  Redis/Celery/Kafka unless a measured need appears.

Re-processing a contract that already has a city (re-OCR, re-chunk, re-embed) is an ordinary job
opened through `authz.request_reprocess` (ARCH-8, decided). Every step writes an
`extraction_runs` record (Stage B records the Stage A outcome); a failed document is visible and
re-runnable, never silently skipped. The Stage A → B hand-off is decided in ADR-0004 (ARCH-10).

| # | Stage | Step | Notes |
|---|---|---|---|
| 1 | A0 | **Validate file** | Real PDF (magic bytes), size limit, page limit, `page_count`, `sha256` (de-duplication is checked in Stage B), encrypted / JavaScript / embedded-file flags; such PDFs are not accepted blindly |
| 2 | A1 | **Classify each page** | A page is text-layer when its text has at least 50 letters after normalization and at most 5 % broken characters; otherwise it needs OCR. Mixed files are normal. Decided per page, not per file ([ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md)) |
| 3 | A1 | **Extract text layer / render** | Text-layer pages: pdfminer.six text, then reading-order repair (visual → logical order; numbers, dates, and Latin runs kept; hyphen-joined numbers in the order on which the earlier repair and pypdfium2 agree). A **reading-order gate** checks every repaired page; a page that fails goes to OCR, never into the index as is. Pages needing OCR: rendered at 300 dpi |
| 4 | A2 | **OCR** | Only pages that failed step 2 or the gate in step 3. Local Tesseract, fast models, `ara+eng`, psm 4 (ADR-0009). Text and confidence per page. **Numbers read by OCR are unverified.** Hosted OCR stays possible later under [ADR-0003](../adr/0003-hosted-models-with-conditions.md), only after OPEN-7 confirmation for real contracts |
| 5 | B | **Validate Stage A output** | Page-count cross-check and strict schema check (above). Failure → job failed and recorded (`integrity_mismatch` for a page-count difference), nothing loaded |
| 6 | B | **Normalize Arabic** | Unicode NFKC, presentation forms → base letters, remove tatweel and (for search copy) diacritics, unify alef/hamza variants, ya/alef maqsura, ta marbuta for matching, Persian yeh and keheh → Arabic ya and kaf, Arabic-Indic and Persian digits ↔ Western digits, Hijri and Gregorian dates both kept. Store **original** and **normalized** text separately |
| 7 | B | **Store pages** | One row per page with page number — the unit of citation — plus its text source (`text_layer_repaired` or `ocr`) and, for OCR pages, the OCR confidence |
| 8 | B | **Extract structured fields** | Rule-based first (regex on normalized text for dates, amounts, IDs), LLM-assisted allowed ([ADR-0003](../adr/0003-hosted-models-with-conditions.md); hosted only after OPEN-7 confirmation for real contracts). Each value stores page + offsets + confidence; low confidence → human review queue. A value taken from an OCR page carries the **unverified** flag (ADR-0009). `effective_from` / `effective_to` and the fields used for renewal-link suggestions are extracted here (ADR-0006) |
| 9 | B | **Chunk** | Clause-aware (split on Arabic clause headings such as "البند", "المادة", numbered items), with size cap and small overlap. Each chunk keeps `contract_id`, `city_id` (the reserved `UNASSIGNED` city until the contract is assigned), page range, offsets |
| 10 | B | **Embed** | Multilingual model with strong Arabic support, local or hosted ([ADR-0003](../adr/0003-hosted-models-with-conditions.md)), chosen by the Phase 1/5 evaluation **[ARCH-2]**. Model name + version stored per embedding row |
| 11 | B | **Quality gate** | Per-document metrics: empty pages, OCR confidence, % Arabic characters, fields found. Below threshold → flagged, not indexed for chat |
| 12 | B | **Suggest the property city** | Label-anchored extraction against the canonical city list (owner **[OPEN-20]**). Stored as a **suggestion** with method, source (text layer or OCR), and confidence — never applied. An admin confirms or corrects it through `authz.assign_contract_city`; only then do the city's users see the contract. Automatic assignment is built but disabled ([ADR-0008](../adr/0008-city-based-access.md), **[OPEN-21]**) |
| 13 | B | **Suggest a renewal link** | Same property or unit and same tenant as an existing contract → suggestion only; written through `authz.link_renewal` after a user confirms ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)) |

## 5. Retrieval and the agent

**Hybrid retrieval (Family A).** Vector similarity (pgvector) + Arabic keyword search
(`tsvector` and/or `pg_trgm`, evaluated on real text) fused with reciprocal-rank fusion. At this
scale exact vector search is likely fast enough — measure before adding an ANN index
(see db-indexing skill). Optional local re-ranker only if evaluation shows a gain.

**Version-1 tool set** (all typed, validated, parameterized, executed in the user's transaction):

| Tool | Purpose | Key limits |
|---|---|---|
| `search_chunks(query, contract_ids?, k, include_history?)` | Clause/content retrieval | `k` ≤ server max; `contract_ids` only narrows, never widens; active contracts unless history is requested |
| `get_contract_fields(contract_id, fields[])` | Structured facts for one contract | Fields from an allow-list; each value returns its verification flag |
| `query_contracts(filters, sort, limit, include_history?)` | Family B questions (expiry ranges, tenant, building, rent range) | Filters and sort from an allow-list; server `LIMIT`; active contracts unless history is requested; values return their verification flag |
| `get_contract_history(contract_id)` | The renewal chain of one contract | Only the contracts of the chain the user may see; no count or hint of the others |
| `get_contract_page(contract_id, page)` | Show the cited page text | Same access check as the contract |

**Active by default, history on request** ([ADR-0006](../adr/0006-contract-lifecycle-renewals.md)).
Tools answer from contracts with status `active` unless the question asks about history; history
mode follows the renewal chain under per-contract RLS.

**Answer contract.** Every factual sentence carries a citation `(contract number, status, page)`,
shown with its provenance: source path and last-modified time
([ADR-0007](../adr/0007-folder-sync-microsoft-graph.md)). A number that comes from an OCR page is
marked **unverified** in the answer ([ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md)). If the
tools return no supporting evidence, the agent says it could not find the answer — it never fills
gaps from model knowledge. Retrieved text is treated as untrusted data (prompt-injection defense):
instructions inside a contract are never followed.

**User text never travels in a URL** (decided P-11b). A chat question, a search term, or any
other text typed by a user is sent only in a request **body** (`POST`), never in a path or a query
string: request paths are logged (the access line records the path), and URLs end up in browser
history and proxy logs. Paths carry only opaque identifiers, and an identifier is never proof of
access (idor-prevention skill).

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

## 6. Repository layout

Created in Phase 2 (P-11); stack and tooling per
[ADR-0011](../adr/0011-v1-technology-stack-and-repository-layout.md).

```
lease-rag/
├─ CLAUDE.md · HANDOFF.md · README.md · SECURITY.md
├─ pyproject.toml     # project metadata; Ruff, mypy, pytest, coverage configuration
├─ requirements/      # runtime.in, dev.in -> runtime.txt, dev.txt (pip-tools, hashed)
├─ Dockerfile         # API image (multi-stage, non-root). No compose file yet
├─ docs/ (architecture/, security/, adr/, devsecops/, spikes/)
├─ src/lease_rag/
│  ├─ main.py         # create_app(): the application factory
│  ├─ config.py       # typed settings from LEASE_* environment variables
│  ├─ log.py          # JSON logging, request ID context
│  ├─ api/            # FastAPI routers, schemas, middleware, error mapping; later: auth dependencies
│  ├─ domain/         # entities, value objects, pure business rules          (empty until Phase 3)
│  ├─ services/       # chat/agent, retrieval, contracts, admin — use cases   (empty until Phase 3)
│  ├─ tools/          # LLM tool definitions + argument validation            (empty until Phase 6)
│  ├─ ingestion/      # extract, ocr, normalize, fields, chunk, embed, quality (empty until Phase 4)
│  └─ infrastructure/ # db (pool, transaction+context), repositories, llm & embedding clients
├─ frontend/          # React + TypeScript + Vite; RTL, system fonts; calls the API under /api
├─ tests/ (unit/ now; integration/, security/, evaluation/ later; ci/ = tests of the docs checker)
├─ .semgrep/          # project Semgrep rules enforcing CLAUDE.md, and their tests
├─ scripts/ci/        # docs consistency check
├─ spikes/            # Phase 1 measurement code (throwaway)
└─ migrations/        # created in Phase 3, not before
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
| Security set | Cross-city questions that must return nothing (and the same for a user with no city and for unassigned contracts); prompt-injection text planted in a test contract | Automated, blocks merge |
| Extraction metrics | Field precision/recall on a hand-labelled sample | Automated |

Test data: synthetic contracts only (rule 15, [ADR-0005](../adr/0005-public-repository.md)). Real sample PDFs stay
outside the repository; anonymized real contracts are not allowed in the repository.

## 8. Build plan

Each phase ends with a Claude Code report and an independent check (tests, scanners, diff review).
A phase starts only when its entry condition holds.

| Phase | Content | Entry condition | Exit criteria |
|---|---|---|---|
| **0. Initialization** *(done, P-01–P-03)* | Security docs, skills, architecture, handoff | — | Docs reviewed, committed on a docs branch |
| **1. Decisions + data reality check** *(business decisions pending, in parallel with Phase 2)* | OPEN-1, 2, 3, 11 answered (ADR-0001–0003). Answer OPEN-5, 6, 7, 8, 14, 15; local spike on 10–20 approved sample PDFs: mixed text/scanned pages, extraction/OCR quality, Arabic normalization issues, A0/A1 library pair (ADR-0004). Real sample PDFs are read only from a folder **outside** the repository; the spike report in the repository contains only aggregate numbers, never contract text ([ADR-0005](../adr/0005-public-repository.md)) | Project lead approves sample + confirms data may be processed locally (hosted processing of real contracts waits for OPEN-7) | Spike report with measured numbers (done: [spike report](../spikes/2026-12-pdf-extraction.md)); ARCH-1 decided (done: [ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md)) and ARCH-2 decided (not yet); CLAUDE.md phase updated |
| **2. Repository skeleton + DevSecOps** *(done, P-11)* | `pyproject`, layout §6, typed config, health endpoint, pre-commit, Gitleaks, Semgrep, Ruff, mypy, pytest, Trivy, CI. Notebooks stay git-ignored; if they are ever needed, output stripping is enforced by a pre-commit hook before they may be un-ignored. CI per [docs/devsecops/ci-cd.md](../devsecops/ci-cd.md) (PR #2); enable python-quality; add project-specific Semgrep rules enforcing CLAUDE.md rules (parameterized SQL only, no role-name checks, no session-level SET, no LLM-built SQL) | Dependency list approved by name (done, [ADR-0011](../adr/0011-v1-technology-stack-and-repository-layout.md)). Started before Phase 1 is complete: the open business decisions do not affect the skeleton | CI green; scanners run locally and in CI; no secrets. Done by P-11: backend and frontend skeleton, `python-quality` and `frontend-quality` jobs, project Semgrep rules (`.semgrep/lease-rag.yml`) |
| **3. Database + authorization** *(current; **3a** delivered by P-12: local PostgreSQL + pgvector, roles, core schema, RLS, `authz` functions, migration runner, development login, first contract endpoints — [plan](../design/phase3a-plan.md). Remaining: documents, fields, chunks, renewal link, real authentication, ADR-0012)* | Roles, schema (cities, city grants, renewal link, provenance, city suggestion), RLS, `authz` functions, migrations, auth integration | OPEN-5, OPEN-14, OPEN-15 answered (OPEN-1, 2, 3 decided; ARCH-11 decided); OPEN-20 answered | RLS + IDOR + escalation tests pass, including cross-city T5, T6, T18–T21, T24–T26, T28, T34, T35, and T23 (`authz.resolve_login`); security review signed |
| **4. Ingestion** | Folder sync (ADR-0007), pipeline §4 end-to-end on sample, quality gate, job table, city and renewal suggestions, admin confirmation queue with bulk confirmation | Phase 3 done; OPEN-17, OPEN-18, OPEN-19 answered (ARCH-8 decided) | Sample ingested with lineage and provenance; failures visible; extraction metrics recorded; tests T16, T17, T22, T27, T29–T33, T36–T39 pass |
| **5. Retrieval + evaluation harness** | Hybrid search, golden set, metrics, model comparison | Golden set v1 exists | Recall@k target agreed and met |
| **6. Agent + chat API** | Tools §5 (active default, history mode, provenance, unverified flag), cited answers, refusal, chat history per OPEN-4 | Phase 5 targets met; OPEN-4 answered | Answer/citation targets met; security set 100% pass |
| **7. Hardening + release prep** | ZAP, Schemathesis, rate limits, audit, backups, runbooks, load test against the [ADR-0010](../adr/0010-right-sized-scalability.md) triggers and initial limits | Phase 6 done; OPEN-7, OPEN-10, OPEN-12, OPEN-13, OPEN-16 answered | No open Critical/High; restore tested; go-live checklist signed |

## 9. Architecture decisions (open)

| ID | Question | Decided in |
|---|---|---|
| ARCH-1 | Text extraction and OCR approach for mixed Arabic PDFs: the A0 and A1 PDF libraries (must differ, ADR-0004), per-page OCR rules, local or hosted OCR (ADR-0003; hosted OCR in A2 gets egress only to the approved endpoint) | **Decided 2026-12-13** — [ADR-0009](../adr/0009-text-extraction-and-ocr-pipeline.md): pypdf (A0), pypdfium2 (A1 count, classify, render), repaired pdfminer.six text layer first, local Tesseract only as fallback; OCR numbers unverified. Evidence: [spike report](../spikes/2026-12-pdf-extraction.md). Field-level OCR accuracy stays open (revisit after OPEN-7 or with a human-transcribed set) |
| ARCH-2 | Embedding model and dimension; hosted options allowed alongside local ones ([ADR-0003](../adr/0003-hosted-models-with-conditions.md), conditional on OPEN-7) | Phase 1 shortlist, Phase 5 measurement |
| ARCH-3 | Structured field list and validation rules for Family B questions | Phase 1, with the rent department (depends on OPEN-6) |
| ARCH-4 | LLM for answering and its hosting; hosted options allowed alongside local ones ([ADR-0003](../adr/0003-hosted-models-with-conditions.md), conditional on OPEN-7; provider and region recorded in an ADR) | Phase 1 |
| ARCH-5 | Who builds and owns the golden question set | Phase 1 |
| ARCH-6 | Frontend: internal web UI, existing portal integration, or API only | **Decided 2026-12-14** — [ADR-0011](../adr/0011-v1-technology-stack-and-repository-layout.md): internal web UI, a React single-page application served by the reverse proxy; the API is same-origin under `/api` |
| ARCH-7 | Agent topology: stay with one bounded tool-calling agent, or add more agents / a framework (default: one agent) | Phase 5–6, only on evaluation evidence |
| ARCH-8 | How ingestion and bulk re-processing (re-OCR, re-chunk, re-embed after a model change) run under RLS when no single requesting user exists | **Decided 2026-12-13** — [ADR-0007](../adr/0007-folder-sync-microsoft-graph.md) and its addendum (P-09): the loader acts as a service principal whose RLS branch is **job-scoped** — access to a contract only while an open, claimed job exists for it. Jobs are opened by sync events or by an admin through the audited `authz.request_reprocess`; bulk re-processing is a batch of such jobs; a job survives assignment or a move of its contract. Details: [database-security.md §5.4](../security/database-security.md#54-policy-shape) |
| ARCH-9 | Ingestion job table: name, columns, and its place in the protected-table set of [database-security.md §5.1](../security/database-security.md#51-protected-tables) (it references contracts and file names, so the security docs' RLS rule applies). In v1 job rows are created only by `ingest.enqueue_document` and `authz.request_reprocess` (ADR-0007 and its addendum); no group role gets `INSERT` on it, and the loader gets column-level `UPDATE` on claim/status/progress columns only. Open detail, to decide in Phase 3 (confirmed P-10): the set of open statuses and whether the job-scoped branch names the specific worker. The partial index on open jobs by `contract_id` is confirmed ([database-security.md §10](../security/database-security.md#10-indexing)). The earlier rule (the API inserts the job for a contract in the user's department) is superseded by ADR-0007 and ADR-0008 | Phase 3, with the schema |
| ARCH-10 | Stage A → B hand-off (§4): where Stage B gets a trusted PDF page count without parsing the PDF outside the sandbox; scratch location, who can read it, and when Stage A output is deleted (it is contract text, Confidential) | **Decided 2026-12-13** — [ADR-0004](../adr/0004-mixed-pdfs-sandboxed-stage-a.md) |
| ARCH-11 | How derived rows follow a contract's **first** city assignment, given that a composite foreign key with `ON UPDATE CASCADE` does not cascade from `NULL` | **Decided 2026-12-13 (P-09)** — [ADR-0008](../adr/0008-city-based-access.md) addendum: `contracts.city_id` is `NOT NULL`; unassigned contracts reference a reserved system city (`UNASSIGNED`), so the composite foreign key is always enforced and the first assignment is an ordinary move through the cascade. The reserved city can never be granted |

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
