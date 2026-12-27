# P-22 to P-24 plan — showroom name, contracts access and upload, chat archive; OCR spike

Status: approved with the decisions below (project lead and Architect, 2026-12-23). **P-22 is
built** (migration 0034, see "As built" in its part); P-23 and P-24 are not. Requirements decided by the project lead on
2026-12-23. Synthetic data only; local development only. Queue: the e2e model-cache fix (#64)
and P-21 ([p21-confirm-dates-rent-plan.md](p21-confirm-dates-rent-plan.md)) come first.

Rules that hold for every part: deny by default; identity and permissions from the server-side
session only; permission checks, never role names; RLS `ENABLE` and `FORCE` on every new table
with contract-derived data; parameterized SQL only; missing and forbidden both answer `404`;
no contract text, names or file names in logs; every foreign key and every column used in an
RLS predicate is indexed; runtime is `lease_app`, writes that need more go through
`SECURITY DEFINER` functions that check the permission and write the audit row.

The questions of each part were decided on 2026-12-23 and are recorded as OPEN-27 (P-22),
OPEN-28 (P-23) and OPEN-29 (P-24) in `docs/security/database-security.md`. Each part lists its
decisions; where a decision changes the text above it, the decision wins.

---

## P-22 — Showroom name

### Requirement

The file name of every incoming PDF is the showroom name (for example «معرض العليا.pdf»). It is
stored as the contract's showroom name, confirmed or corrected by the administrator in the P-21
confirmation step, and usable as a filter in the chat tools. The file name is never used for a
storage path.

### What exists

- A document enters only through `ingest.enqueue_document` / `ingest.enqueue_version`
  (migration 0019). `contract_documents.source_path` already holds the path reported by the
  source (confidential, RLS-protected, never logged). The store names files `<sha256>.pdf`.
- F-90: the item ID is never taken from the file name. That rule stays.

### Normalization (one pure function, `domain/showroom.py`, used by every entry path)

Input: the file name as reported by the source. Output: a showroom name, or nothing.

1. Take the last path segment (both `/` and `\` are separators); drop one trailing `.pdf`
   (case-insensitive).
2. Unicode NFC. Remove tatweel. Keep diacritics and letters as written (display value).
3. Reject (no name, reason code only) when the result contains a control or format character
   (Unicode categories Cc, Cf, Cs, Co, Cn; this covers NUL, newlines and the bidirectional
   override characters), or a path separator.
4. Replace every run of whitespace by one space; trim.
5. Reject when empty or longer than 120 characters.

A rejected name does not stop ingestion: the contract enters the confirmation queue with no
suggested showroom name and the administrator types it. A second value, the *match key* (the
name folded as the city matcher folds Arabic: alef variants, ya/alef maqsura, ta marbuta, case,
spaces), is derived in the database for filtering and is never shown.

### Schema (one additive migration)

- `app.contract_documents.showroom_suggested text NULL` (length 1–120): the normalized name of
  that version's file. Written only by the enqueue functions (new parameter).
- `app.contracts.showroom_name text NULL` (length 1–120, no control characters by check
  constraint) and `showroom_key text` generated from it (the match key), with a btree index on
  `(city_id, showroom_key)`; a trigram index only if a real plan asks for it (rule 13).
- Confirmation state: covered by `terms_confirmed_at` of P-21 (one confirmation step, one
  state). `unconfirmed` gains `showroom_name`.
- No table of showrooms in this step (see open questions).

### Permissions and RLS

- No new permission. The name is contract data: it follows the contract's RLS policy (it is a
  column of `app.contracts`; `contract_documents` follows the contract).
- Written only by `authz.confirm_contract` / `authz.confirm_contract_terms` (P-21; the terms
  object gains `showroom_name`), audited with old, suggested and new value.

### API

- Pending items and the terms screen (P-21) carry `showroom_suggested`.
- The contracts list and the contract page return `showroom_name` (and the mark in
  `unconfirmed` while the terms are not confirmed, when the value shown is the suggestion).
- Chat tools: `Filters.showroom` (text, 1–80 characters, matched on the match key with
  `LIKE ... ESCAPE`, as `tenant` and `property` today); rows and `get_contract` show the name;
  `results.filters` does **not** echo the typed text (as for tenant and unit, F-135). Runs in
  the caller's transaction under RLS; a showroom of a city the caller cannot read matches
  nothing and is indistinguishable from a showroom that does not exist.

### Threats

| Threat | Control |
|---|---|
| Path traversal or overwrite through the file name | The name is never part of a path; the store key stays the content hash (later: a generated ID, P-23) |
| Control, bidirectional or very long names breaking screens, logs or CSV exports | Normalization rejects them; a length check and a character check in the database as well |
| Injection through the name (SQL, LIKE wildcards, prompt) | Parameters only; LIKE escaping; the name reaches the model only as data inside a tool result, like tenant names today |
| A file name that holds personal data (a person's name) | Treated as contract data: RLS, never logged, not in audit detail as text for refused names (reason code only) |
| Leaking that a showroom exists in another city | Filters run inside RLS; no "did you mean" from data outside the caller's reach |
| Wrong name silently used | Shown as unconfirmed until the administrator confirms it (P-21 state) |

### Tests

Unit: normalization table (paths, extensions, NFC, spaces, control and bidi characters, length,
Arabic). DB: only the enqueue functions write the suggestion; only the confirmation functions
write the name; a city reader filters only within their cities; read_all across cities; the
audit row. Chat: filter, row text, no echo of the typed text. Catalog tests.

### Decisions (OPEN-27)

1. Free text per contract now. A managed list comes later only if spelling variants become a
   problem.
2. The showroom never suggests the city.
3. A new version under a different file name keeps the confirmed name and flags the contract
   «يحتاج مراجعة» (the P-21 review flag) until an administrator decides.
4. City readers see the showroom name.

### As built (PR `feat/p22-showroom-name`, migration 0034)

| Plan | As built | Why |
|---|---|---|
| `app.contracts.showroom_key`, generated, with a btree index on `(city_id, showroom_key)` | Not added. The chat filter folds both sides in the statement | The filter is a "contains" match; a btree does not serve it and no query plan asks for the index (rule 13). At 1,000 contracts the fold runs over the rows RLS already allows |
| The enqueue functions get a new parameter | New overloads with one more argument (`ingest.enqueue_document`, `ingest.enqueue_version`, internal `ingest._enqueue`); the functions of 0023 without it stay and store no suggestion | Additive: nothing is dropped. The registration tool calls the new ones |
| A rejected name does not stop ingestion | Also in the database: a name the column check would refuse is stored as `NULL`, the registration goes on, and the audit row says `showroom: refused` without the text | The Python rule is the first check, not the only one |
| The terms object gains `showroom_name` | Optional key: text sets the name, `null` clears it, a missing key leaves it. `authz._terms_problem` and `authz._write_terms` of 0033 are restated; the three confirmation functions are unchanged | The terms screen of #69 sends the seven keys of P-21; it keeps working until it sends the name |
| Audited with old, suggested and new value | In the audit detail of the terms confirmation, key `showroom`, only when the call named the showroom | As planned |
| A reason for a correction | A changed showroom name alone needs no reason | The reason rule of OPEN-26 is about the dates and the rent. **For the Architect to confirm** |
| `unconfirmed` gains `showroom_name` | Yes, on the contracts list and page, whenever the contract has no name and the current version suggests one: the suggestion is shown and marked, also after the terms are confirmed | Architect review of #73: a confirmation without the `showroom_name` key (what the terms screen sends today) leaves the name empty, and the suggestion must not disappear silently |
| Pending items and the terms screen carry `showroom_suggested` | `GET /api/admin/contracts/{id}/terms` carries `showroom: {name, suggested}`; the pending list is unchanged | As for P-21: the terms `GET` works for a waiting contract, and the pending list's shape is parsed strictly by the frontend |
| Decision 3: a new version under a different file name flags the contract | Derived at read time: the current document's suggestion differs from the confirmed name and from `app.contracts.showroom_seen`, the suggestion the terms were last confirmed beside (written by `authz._write_terms` at every confirmation) | The first build compared with the last document registered before the confirmation, which is wrong when that document never became current (review of #73). The document of the confirmed run is in `app.extraction_runs`, which `lease_app` cannot read; one column written by the definer needs no new privilege for `lease_app` or the loader |
| Chat: `Filters.showroom`; rows and `get_contract` show the name; no echo | As planned. The filter and the rows use the name the list shows: the contract's name, or the suggestion while it has none | The chat and the list must not disagree |
| Frontend | The contracts parser accepts `showroom_name` and the new `unconfirmed` name; the list and the contract page show the name with the existing mark. The terms screen (#69) is not changed here | Without the parser change a contract with a suggested name would be refused as malformed |

Not in this PR: the reader view of OPEN-28 (P-23); a showroom filter on `GET /api/contracts`;
showing the name in chat `results` rows (their shape is parsed strictly).

---

## P-23 — Contracts access and upload

### Requirement

- Administrators: a full contracts table (all fields, statuses, confirmation state, actions).
- City readers: a simplified list of their cities' contracts only (fewer fields).
- A new permission that the administrator grants to chosen users, limited to their cities:
  upload new contracts and replace or renew existing ones, with upload security, audit, and the
  normal ingestion and confirmation flow.

### What exists

- `GET /contracts` and `GET /contracts/{id}`: one shape for everyone, RLS decides the rows.
- Renewal links (`renews_contract_id`, ADR-0006) and document versions (`ingest.enqueue_version`,
  `is_current`), both set today by the sync path and the administrator's confirmation.
- Stage A checks a file inside sandboxes without network: size (20 MB), page count (100),
  encryption, structure. The API has no upload endpoint and no write access to the store.

### Two views

- `GET /contracts` (simplified, every reader): contract number, showroom name, city, status,
  start and end date, `unconfirmed`, `needs_review`. Rows by RLS as today. No rent, no parties,
  no document provenance.
- `GET /admin/contracts` (full): everything above plus annual rent, lessee, unit, confirmation
  state (number, terms), current version and count of versions, pending newer version, review
  flag, archived, who confirmed and when, and the actions the caller may take. Server-side
  filters, sort and keyset pagination.
  Permission: a new permission `contract:read_details` on the `administrator` role (not a
  role-name check). Rows still come through RLS: an administrator sees all contracts because
  the role holds `contract:read_all`, not because of this endpoint.
- Which fields a reader may see is a business rule: see open questions. The API returns only
  the fields of the view; the frontend hiding a column is never the control.

### Upload permission

- New permission `contract:upload`. Not part of any role by default; granted per user by the
  administrator, like city grants: a new assignable role `contract_uploader` holding only this
  permission (roles stay the unit of granting; the import and bootstrap rules for reserved
  roles do not change).
- Scope: the uploader's own city grants (`app.user_cities`). `contract:read_all` never widens
  an upload: an upload always names one city the user holds.

### Upload flow

1. `POST /uploads` (multipart: `file`, `city_id`, `kind` = `new` | `version` | `renewal`,
   `contract_id` for the last two). CSRF and Origin checks as every state-changing request.
2. The API streams the body to a quarantine volume under a generated name (UUID); it stops at
   the size limit and never holds the file in memory. It checks, before anything is stored for
   good: the first bytes are `%PDF-`, the declared content type is `application/pdf`, the size
   is 1 byte to 20 MB, the per-user and global rate and quota limits hold.
3. It computes the SHA-256 while streaming and calls `ingest.submit_upload(...)` (new,
   `SECURITY DEFINER`): checks `contract:upload`, that the city is active and held by the
   caller, and for `version` / `renewal` that the target contract is readable by the caller,
   in one of the caller's cities, confirmed and not archived. It writes the upload row, the
   audit row, and enqueues the document through the same internal path as
   `ingest.enqueue_document` / `enqueue_version`. Refusals answer `404` (target) or a fixed
   code (limits), never a detail about a contract the caller cannot read.
4. A mover that holds the store's write access (the ingest side, not the API) moves the file
   from quarantine into the store under its generated ID and marks the upload ready; Stage A
   then runs as for every document (page limit, encryption, structure, OCR). A file that fails
   Stage A is deleted from the store and the upload is marked rejected with a reason code.
5. The contract enters the confirmation queue. The uploader's city is a **suggestion**; the
   administrator confirms city, number, terms and showroom name (P-21, P-22). Until then the
   contract is in the unassigned city and readable only by administrators, as today. A `renewal`
   proposes the link; the confirmation sets it (`authz.confirm_contract` with `renews`, as
   today). A `version` becomes current only by the existing version rules.

The original file name is used for one thing only: the showroom suggestion of P-22, after
normalization. Paths, store keys and item IDs are generated by the server.

### Upload is asynchronous (design update, 2026-12-24)

Decided by the project lead and the Architect. It refines steps 1 to 5 above; where the two
differ, this section holds.

**The request does the cheap, bounded work only.** `POST /uploads` validates (session,
permission, city, target, limits, magic bytes, size while streaming), writes the file to
quarantine, calls `ingest.submit_upload` (upload row, audit row, one job) and answers
`202 Accepted` with `{upload_id, state: "queued"}`. No parsing, no page count, no OCR, no
ClamAV scan and no store write happen in the request: all of them run later, outside the API
process. A refusal is decided before the `202` and creates no job.

**One job per file, one queue.** An upload creates exactly one row in `app.ingestion_jobs`
(ADR-0010 §6: the PostgreSQL job table, no second queue, no broker). `app.uploads` is not a
queue: it records who uploaded what and links to the job (`job_id`) and the document. Nothing
polls `app.uploads` for work. A request with several files is several uploads, each with its
own job and its own state. The same file for the same target answers the existing upload
(idempotent by SHA-256, as today).

**States the uploader sees.** Five, derived at read time from rows that already exist; none is
stored a second time.

| Shown to the uploader | Derived from |
|---|---|
| `queued` «في الانتظار» | The upload is accepted and its job has not started: no job yet (file still in quarantine, scan or move pending), or job `queued` with no attempt made |
| `processing` «قيد المعالجة» | Job `running`; or job `queued` again after a failed attempt (waiting for its retry) |
| `awaiting_confirmation` «بانتظار التأكيد» | Job `succeeded`, the version is loaded, and the administrator has not confirmed it yet (a new contract in the reserved city; a version or renewal not yet decided) |
| `confirmed` «مؤكد» | The administrator confirmed the contract (city and number; with P-21 also the terms), or accepted the version or renewal |
| `rejected` «مرفوض» | Final, with a reason code: the scan or the mover refused the file; job `failed`, `integrity_mismatch` or `dead`; or the administrator rejected the upload |

`rejected` carries one code from a fixed list the uploader can act on: `not_a_pdf`,
`encrypted`, `too_many_pages`, `too_large`, `damaged`, `malware`, `no_readable_text`,
`duplicate`, `rejected_by_admin`, `try_again_later` (attempts used up for a reason that is not
the file's fault). Internal error classes (`last_error_class`) are mapped to these codes on
the server; the raw class, the worker name and attempt counts are not shown to the uploader.

**Retries and the dead letter, as the uploader sees them.** The job rules stay as they are
(`ingest.fail_job`): a retryable failure goes back to `queued` with a pause of 60 s × 2^attempts
(at most 1 hour) until `max_attempts` (3) is reached, then `dead`; a failure of the file itself
is `failed` at once; a worker that dies is noticed when its lease (300 s) ends. For the
uploader a retry is still `processing`: nothing to do, no error shown. Only the final states
become `rejected`. A `dead` job is shown as `rejected` with `try_again_later`, and it also
appears to administrators in the needs-attention list, who can run it again
(`authz.request_reprocess`, a new job); the upload then returns to `processing`. The uploader
is never asked to upload the same file again for a failure that is ours.

**Polling.** No notifications and no server push (OPEN-28, 8). `GET /uploads` returns the
caller's own uploads (newest first, keyset pagination) and `GET /uploads/{id}` one of them
(`404` when it is not the caller's). The frontend polls only while it shows an upload that is
`queued` or `processing`, with backoff: 2 s, 4 s, 8 s, … up to 30 s, reset when a state
changes, stopped when the tab is hidden and when every shown upload is in a state that only an
administrator can change (`awaiting_confirmation`) or is final. The response carries
`Retry-After` with the suggested pause, so the server can slow the clients down. Polling counts
against the normal API rate limit; one list request covers all of a user's uploads, so a page
never polls per file.

**OCR concurrency limit.** OCR is the expensive step (CPU, about seconds per page). The limit
is global and enforced on the worker side, never by the API: at most N documents in OCR at
once, N = CPU cores of the ingestion host minus 2 (ADR-0010, OPEN-22), by configuration. A
burst of uploads therefore makes the queue longer, not the host slower: accepted uploads wait
as `queued`. Admission stays bounded by the limits of OPEN-28 (30 uploads per user per day,
quarantine cap 2 GB) and by a cap on jobs that are not finished (`queued` + `running`): when
it is reached, `POST /uploads` answers `429` with `Retry-After` and stores nothing.

**Load-test plan (before real data).** Synthetic PDFs only, on a disposable database and
store, never the dev database.

- Corpus: 1,000 PDFs from `lease_rag.dev.synthetic` (fixed seed): about 60% with a text
  layer, 30% scanned, 10% "handwritten-style" scans; a few hostile ones (encrypted, 101 pages,
  20 MB + 1 byte, not a PDF, truncated) that must be rejected with the right code.
- Run 1, burst: 20 synthetic uploaders submit all 1,000 as fast as the limits allow (the
  per-user daily limit raised for the test only). Run 2, steady: 1 upload every 5 s for an
  hour. Run 3, failure: a worker is killed during OCR; the embedder is stopped for 5 minutes.
- Measured: `POST /uploads` latency (p50, p95, p99; target p95 under 2 s for a 20 MB file on
  the local network, and independent of queue length); time from `202` to
  `awaiting_confirmation` per document kind; queue length and age of the oldest queued job over
  time; documents per hour at the configured OCR limit; CPU and memory of the ingestion host
  (it must stay responsive: search and chat p95 measured during the burst); quarantine and
  store size; count of `dead` jobs (expected 0 without injected faults); after run 3, every job
  ends `succeeded` or with a correct final state, none is lost and none is processed twice.
- Pass: no accepted upload lost; no duplicate document; every rejection has the right code;
  API latency unaffected by the backlog; the backlog drains at the measured rate.
- Tooling: a new development-only script beside `lease_rag.dev.loadgen` (which writes rows
  directly and runs no ingestion, so it does not cover this path).

**Gaps against the current worker code** (read on `main`, 2026-12-24; each is work for the
upload PRs, none is built by this document):

| # | Today | Needed |
|---|---|---|
| 1 | No upload endpoint, no quarantine, no mover, no scan step; the loader reads the store by `<sha256>.pdf`; only `lease_fetch` enqueues (`ingest.enqueue_document`, `enqueue_version`) | `POST /uploads`, quarantine volume, ClamAV step (F-140), mover with store write access, `ingest.submit_upload`, generated store keys for uploads |
| 2 | `ingestion_jobs.kind` allows `sync` and `reprocess` only | A kind for uploads (additive change of the check), so limits and reports can tell them apart |
| 3 | One loader process handles one job at a time (`Loader.run_once` in a loop); each Stage A service works through ready job directories one after another. So OCR concurrency is 1 today, by construction, not by a limit | Several loaders (the claim uses `FOR UPDATE SKIP LOCKED` and unique worker names, so this is supported), and an explicit global cap on documents in OCR that holds whatever the number of loaders. ADR-0010's "concurrency cap per job type" is not in the code |
| 4 | `ingest.claim_job` takes the oldest available job (`available_at`, `created_at`); no fairness between submitters | **Accepted (Architect, 2026-12-24): oldest first stays.** The per-user limits are low (OPEN-28 decision 4), so one uploader cannot hold the queue for long. No change to `ingest.claim_job`. Look at it again if the limits are raised |
| 5 | No cap on unfinished jobs; nothing refuses work when the backlog is long | The admission cap above (`429`), checked in `ingest.submit_upload` |
| 6 | Job state is readable by the loader (job-scoped policies) and, indirectly, by administrators (needs-attention). An uploader can read none of it | The uploader's states come from `app.uploads` under RLS (own rows) joined to the job by a definer function or view that returns the five states and the reason code only |
| 7 | Final failures mark the document version (`attention`) for administrators; error classes are internal codes | The mapping from error classes to the uploader's reason codes, kept in one place and tested for every class the loader can raise |
| 8 | A `dead` or `failed` job is run again only through `authz.request_reprocess` by an administrator (a new job) | Link the new job to the upload, so its state follows the re-run |
| 9 | When idle the loader sleeps 5 × `ingest_poll_seconds` (10 s by default) before it looks again | Acceptable (an upload starts within 10 s). `LISTEN/NOTIFY` is not needed at this size |
| 10 | Stage A waits up to `ingest_stage_a_timeout_seconds` (1,800 s) per job; a 100-page scan at a few seconds per page fits | Confirm with the load test; the OCR spike may change the per-page cost |
| 11 | No measurement of queue length or age | Two numbers for the administrator (queued jobs, age of the oldest), from an index-only query; an alert threshold is an operations decision |
| 12 | The API image has no write access to any volume | It gains write access to quarantine only; the store stays read-only for it |

### Schema (additive migration)

- `app.uploads`: `id uuid` (generated; also the quarantine and store key), `uploaded_by`,
  `city_id` (the suggested city), `kind`, `target_contract_id NULL`, `sha256`, `size_bytes`,
  `status` (`received`, `stored`, `rejected`: the steps before a job exists, and a rejection
  by the scan, the mover or the administrator; everything else is read from the job),
  `job_id NULL`, `reason_code NULL`,
  `showroom_suggested NULL`, `document_id NULL`, `created_at`. Foreign keys indexed; index on
  `(uploaded_by, created_at)` for the quota and the uploader's own list.
- RLS on `app.uploads` (`ENABLE`, `FORCE`): a user reads their own rows; holders of
  `contract:read_details` read all. No direct insert or update by `lease_app`: only
  `ingest.submit_upload` and the mover's function write.
- Permissions `contract:upload`, `contract:read_details`; role `contract_uploader`.
- Store key: today `<sha256>.pdf`. Uploads use the generated ID; whether the sync path moves to
  generated IDs too is an open question (the hash stays as a column for duplicate detection).

### API

`POST /uploads` (`202`); `GET /uploads` and `GET /uploads/{id}` (the caller's own uploads and
their state, no content; see "Upload is asynchronous");
`GET /admin/contracts`; `GET /contracts` gains the showroom name. Granting and revoking the
uploader role uses the existing user management endpoints.

The exact contract (fields, codes, filters) is in `docs/design/frontend-api-needs.md`,
"Contracts access and upload (P-23)" (Architect decisions, 2026-12-24). Where it differs
from this part it holds: `city_id` is sent for `new` only (a version or renewal uses the
target's city); a duplicate of the caller's own upload answers `200` with it, any other
duplicate becomes `rejected: duplicate`; the reader list has no `needs_review`.
OPEN-31 (decided 2026-12-24) changes "Upload permission" above: the `administrator` role
holds `contract:upload`, and a caller with both `contract:upload` and
`contract:assign_city` may upload into any active city that is not the reserved one and
target any confirmed, not archived contract they can read. Every other uploader stays in
their own cities; `contract:read_all` alone never widens an upload.

### Threats

| Threat | Control |
|---|---|
| IDOR: replacing or renewing a contract the user cannot read, or in another city | The definer function checks the target under the caller's access and city grants; `404` for missing and forbidden; DB tests per case |
| Uploading into a city the user does not hold; client-chosen city | The city must be in the caller's grants; it is only a suggestion until the administrator confirms |
| Not a PDF, polyglot or malicious PDF | Magic bytes and content type at the API; the file is parsed only inside the Stage A sandboxes (no network, read-only, resource limits), never in the API process; no rendering of the original in the browser without the existing page pipeline |
| Very large file, many pages, decompression bomb | Streamed with a hard byte limit; page limit and object-walk limit in Stage A; OCR timeout |
| Flooding (storage, OCR CPU, the confirmation queue) | Per-user rate limit and daily quota, global in-flight limit, quarantine cleaned by the scheduled job |
| Path traversal, overwrite, client-supplied paths | Generated IDs only; the client's file name never reaches the file system |
| Replacing a good contract with a wrong document | A version or renewal changes nothing visible until the administrator confirms; previous versions are kept (nothing deleted, OPEN-5) |
| Duplicate uploads | Same SHA-256 for the same target answers the existing upload (no second job) |
| Stored cross-site scripting through file name or showroom text | Normalization of P-22; values are rendered as text |
| CSRF on upload | Same Origin and session checks as other writes; no cross-origin upload |
| Privilege creep: the API gaining store or ingest powers | The API writes only to quarantine; the store stays read-only for it; state changes only through definer functions |
| Personal data in logs | Log the upload ID, size and reason code only; never the file name or content |

### Tests

DB: every refusal of `ingest.submit_upload` (no permission, city not held, inactive city,
target unreadable, other city, archived, unconfirmed target); RLS of `app.uploads` (own rows,
administrator, nobody else); audit rows; no direct writes by `lease_app`. API: magic bytes,
content type, size limit while streaming, quota, `404` cases, the two contract views return
exactly their field lists (allow-list tests) and a reader gets `404`/`403` on the admin view as
the existing endpoints do. End to end on the compose stack with a synthetic PDF: upload, Stage
A, queue, confirmation, visible to the city's readers. Catalog tests.

### Decisions (OPEN-28)

1. Reader view: number, showroom, city, status, dates. No rent, no parties.
2. An uploader sees the status of their own uploads only. They see the contract after the
   administrator confirms it into one of their cities.
3. A renewal is proposed by the uploader and decided by the administrator.
4. Limits: 30 uploads per user per day, 20 MB per file, 100 pages, quarantine cap 2 GB (a new
   upload is refused while the quarantine is full).
5. ClamAV in a separate container is required before real data (go-live blocker,
   finding F-140). The upload flow gets the scan step between quarantine and
   store; in development the step is present and may be switched off, never in production.
6. Generated store keys for uploads only, for now. The sync path keeps `<sha256>.pdf`.
7. Upload is the primary path. Folder sync stays optional, pending IT (OPEN-17, OPEN-18).
8. No notifications. The uploader's list shows the status.

---

### As built, part 1 (PR `feat/p23-admin-contracts`, migration 0036)

- Migration `0036_contract_details_upload_right.sql`, additive: permissions
  `contract:read_details` and `contract:upload`; role `contract_uploader`
  (`00000000-0000-0000-0001-000000000005`, `contract:upload` only); the `administrator` role
  holds both; functions `authz.fold_search`, `authz.contract_confirmers`,
  `authz.list_uploaders` and `authz.update_user` with `can_upload`. No table, no policy, no
  index, no change to a grant on a table.
- `GET /api/admin/contracts` reads under RLS; the permission adds no row. Filters, the four
  orders in both directions (empty values last, ties by contract ID), a cursor bound to the
  order and the filters, and `total`. A row read only through `contract:read_all` is audited
  (`contract.read`, `read_all`, operation `table`), for the returned page only.
- `q` is compared with `position()` over `authz.fold_search` on both sides. No index: at
  about 1,000 contracts the list is a sequential scan of one small table (db-indexing: no
  index without a measured need). To be measured again if the number of contracts grows.
- `scope=upload_target` on `GET /api/contracts`; `can_upload` on `PATCH /api/admin/users/{id}`
  and in the user list; the field code on the `422` of the two terms routes.
- Not in this part: `app.uploads`, the upload routes, the quarantine, the limits, ClamAV.

## P-24 — Chat archive

### Requirement

A sidebar list of past conversations. Owner-only: no one else, administrators included, reads
them. Automatic deletion after 90 days by a scheduled job, plus deletion by the user. Archived
answers are contract-derived data: on reopening, access to every cited contract is checked
again and content the user can no longer read is hidden. No archive text in logs.

### What exists

- `POST /chat` is stateless: the browser sends the earlier turns; nothing is stored.
- The scheduled `worker` runs `maint.purge_expired()` as `lease_maint`.

### Schema (additive migration)

- `app.chat_conversations`: `id`, `owner_user_id` (indexed), `title` (text, 1–80, derived from
  the first question, see below), `created_at`, `last_message_at`, `expires_at` (indexed).
- `app.chat_messages`: `id`, `conversation_id` (indexed), `owner_user_id` (indexed, copied, so
  the RLS predicate needs no join), `position`, `role` (`user` | `assistant`), `content` (text,
  length-limited), `results jsonb NULL` (the `results` events of that answer, already limited
  to fixed keys), `created_at`.
- `app.chat_message_sources`: `message_id` (indexed), `owner_user_id` (indexed), `position`
  (the citation number), `contract_id` (indexed, foreign key), `page_number NULL`. One row per
  cited source: this is the lineage that makes the re-check and the deletion possible (rule 8).
  The cited passage text is **not** stored: it is read again from the contract at reopening.
- Retention: a contract or document that is deleted or archived cascades to its source rows;
  the messages that cited it are treated as "source no longer available" (see reopening).

### Permissions and RLS

- `ENABLE` and `FORCE` on the three tables. One policy each, for `lease_app` only:
  `owner_user_id = current user` (transaction-local setting, as every policy), for select,
  insert, update and delete. No `contract:read_all` branch, no administrator branch, no
  permission that widens it. `lease_maint` gets no select: the purge runs inside a definer
  function that deletes by `expires_at` and returns counts only.
- No new permission. A user without `contract:read` cannot chat today and stores nothing.
- Backups and the database owner are outside RLS by nature: stated as a limit, not hidden (see
  threats and open questions).

### Writing

`POST /chat` gains an optional `conversation_id`. After the answer is complete and grounded,
the API stores, in the caller's transaction: the user turn, the final answer text **as sent to
the user after grounding** (never raw model output or dropped sentences), its `results`, and
its source rows. A refused, rate-limited or failed request stores nothing. The server, not the
client, supplies the earlier turns to the model from the stored conversation (after the
re-check below), so a client cannot inject history.

### Reopening (the access re-check)

`GET /chat/conversations/{id}` in the caller's transaction:

1. The conversation is found only through RLS (another user's ID answers `404`).
2. For every assistant message, each source row is checked against the caller's **current**
   access, by reading the contract through the normal RLS path.
3. A message whose sources are all still readable is returned as stored, with fresh citation
   panels read from the contract now.
4. A message with any source that is no longer readable (city grant removed, contract archived,
   moved, deleted, or the user lost `contract:read`) is returned as a placeholder — «هذا الرد
   يستند إلى عقود لم تعد ضمن صلاحياتك» — with no text, no `results`, no contract number. The
   whole message is hidden, not only the citation: one sentence can draw on several sources and
   the text itself carries the contract's content.
5. `results` rows are filtered the same way per `contract_id`; a summary (count, total) computed
   over contracts is hidden when any contract of that answer is no longer readable.
6. Hidden messages are not sent to the model as history either.

The user's own questions are shown as typed. The title is the first question, trimmed; it is
the user's own text.

### Deletion

- `DELETE /chat/conversations/{id}` and "delete all": hard delete in the caller's transaction
  (cascade to messages and sources). Audited with the conversation ID and counts only.
- Scheduled: `maint.purge_expired()` also deletes conversations with `expires_at < now()`
  (`expires_at` = last message + 90 days; see open questions), returning counts.
- A user who is deactivated or deleted: see open questions.

### API

`GET /chat/conversations` (the caller's list: id, title, last message time; keyset
pagination), `GET /chat/conversations/{id}`, `DELETE /chat/conversations/{id}`,
`DELETE /chat/conversations`, and `conversation_id` on `POST /chat`. IDs are UUIDs; every
lookup is scoped to the session user by RLS and by the query.

### Threats

| Threat | Control |
|---|---|
| IDOR: opening another user's conversation by ID | RLS owner policy and a scoped query; `404` for missing and foreign; DB tests with two users and with an administrator |
| Administrators reading chats | No policy branch, no endpoint, no permission; a catalog test fails if a policy on these tables mentions anything but the owner |
| Archive as a way around revoked access (a city grant removed, a contract archived) | Re-check of every source at reopening; no stored passage text; history to the model filtered the same way |
| Contract content outliving the contract (retention) | Source rows carry `contract_id`; deletion cascades; 90-day purge; user delete |
| Archive text in logs, audit or error reports | Log IDs and counts only; audit detail has no text; tests that grep the captured logs |
| Stored prompt injection (an old answer or question steering a later turn) | History is neutralized as today (`neutralize`), server-supplied, and limited to the configured turns |
| Unbounded storage | Per-user limits (conversations, messages per conversation, message length), the 90-day purge |
| Titles leaking contract content in the sidebar | The title is the user's own question, not the answer |
| Database owner, backups and operators can read the tables | Outside RLS; stated in the security document; column encryption is an open question |
| The purge job reading content | It runs a definer function that deletes by date and returns counts; `lease_maint` has no select |

### Tests

DB: owner-only select, insert, update, delete for two users, an administrator, a read_all
reader and the maintenance role; the purge deletes only expired rows and returns counts;
cascades. API: `404` on foreign IDs; reopening after a city grant is revoked hides exactly the
affected messages and results; after the contract is archived; after the grant is given back
(visible again); history sent to the model excludes hidden messages; delete one and delete all;
limits. Log tests: no question or answer text. Catalog tests (policies, grants, snapshot).

### Decisions (OPEN-29)

1. 90 days from the last message of the conversation.
2. Saving is on by default. Each conversation has the option «لا تحفظ هذه المحادثة»: such a
   conversation is never written (`POST /chat` with `save: false` stores nothing and takes no
   `conversation_id`).
3. A user's conversations are deleted when the user is deactivated (inside the function that
   deactivates the user; counts only in the audit row).
4. The whole answer is hidden when any cited contract is no longer readable.
5. Chats are in backups; backups keep 30 days. So a deleted chat can exist in a backup for up to
   30 days more; stated in the security document.
6. No column encryption now. Revisit with server disk encryption.
7. Limits: 200 conversations per user, 100 messages per conversation. At the limit a new
   conversation is refused with a fixed code until the user deletes one; nothing is deleted
   silently.
8. No retention beyond 90 days.

---

## OCR spike (no paid AI) — plan only

### Question

Is there an open-source OCR that reads the scanned Arabic contracts better than the current one
(Tesseract, fast models, `ara+eng`, 300 dpi, CPU), at an acceptable CPU cost and image size,
under a license that allows commercial use? Recommend; do not integrate.

### Why

On the 40-contract synthetic demo set, 19 are scanned; 11 of those 19 missed at least one of
rent, start date and end date because OCR damaged the line (F-138).

### Candidates

The licenses below are **from memory and not verified**. The spike verifies each one from the
project's own repository (license file of the code) **and** from the model card of every weight
file used, at a pinned revision, and records the evidence. A candidate whose code or weights
forbid commercial use, or whose weight license cannot be established, is excluded.

| Candidate | Code license (to verify) | Weights (to verify) | Note |
|---|---|---|---|
| Tesseract 5, `tessdata_fast` (current) | Apache-2.0 | Apache-2.0 | Baseline |
| Tesseract 5, `tessdata_best`, and other page segmentation modes | Apache-2.0 | Apache-2.0 | Cheapest change: same engine |
| PaddleOCR (Arabic recognition model) | Apache-2.0 | to verify per model | Needs PaddlePaddle; image size |
| docTR | Apache-2.0 | to verify; Arabic coverage to verify | PyTorch (already in the embedder image, not the ingest image) |
| EasyOCR (Arabic) | Apache-2.0 | to verify per model | PyTorch |
| Kraken (Arabic print models) | Apache-2.0 | per model, to verify | Built for Arabic-script print |
| Surya | to verify | to verify | **Expected to be excluded**: believed to restrict commercial use |
| Arabic models on Hugging Face (for example Qari-OCR, Arabic-Nougat) | to verify | to verify | Vision-language models: CPU cost likely too high; included only if the license allows |

### Method

- Data: the synthetic scanned set only (`lease_rag.dev.synthetic`, fixed seed; plain scans and
  the "handwritten-style" variant), about 60 scanned contracts with known truth for every
  field. No real contract, no sample folder.
- Each candidate runs in its own throwaway container with **no network at run time** (models
  fetched at build time, pinned and checksummed), CPU only, the same machine and thread count.
- Measures per candidate:
  - field accuracy through the existing `extract_fields`: exact match per field (contract
    number, parties, unit, start, end, Hijri start, rent) and per contract (all fields right);
  - character error rate on the page text against the generated text;
  - CPU seconds and wall time per page, peak memory;
  - image size added to the ingest image, and the dependencies it pulls in;
  - licenses of code and weights with links and the pinned revisions; last release date and
    maintenance state; known vulnerabilities of the added packages (Trivy).
- Also measured, because it may beat any engine change: preprocessing in front of Tesseract
  (deskew, binarization, 400 dpi) and label-tolerant field rules.
- Output: a report in `docs/design/` with the table, the evidence for each license, and one
  recommendation (keep, tune, or replace, with what it would cost to integrate under
  ADR-0009). The spike code lives outside the runtime packages and adds no dependency to the
  runtime or ingest locks.

### Approval

Approved on 2026-12-23: the candidates' packages and models are downloaded into an isolated
container, synthetic data only, licenses verified. Nothing is added to `requirements/` and no
image of the project changes.

### Limits of the result

Synthetic scans are cleaner and more regular than real ones (fonts, stamps, handwriting, skew).
The spike can rule candidates out and rank them; the final choice needs a second run on real
scans inside the environment where real contracts may be processed (OPEN-7).

---

## Order and size

1. #64 (e2e model cache), then P-21 (three PRs, see its plan), then P-22, P-23, P-24.
2. P-22 with P-21's confirmation step (one migration, small).
3. P-23 in three PRs: the two views; the upload path (migration, definer function, API, mover);
   the frontend screens (frontend agent).
4. P-24 in two PRs: schema, RLS and API; the sidebar (frontend agent).
5. OCR spike: independent, can run beside any of the above once approved.

Every step adds its ADR where it decides something lasting: upload path and store keys (amends
ADR-0004/0009), chat archive and its retention (new ADR).
