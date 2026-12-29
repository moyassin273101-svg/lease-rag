# P-23, part 2: uploads — design for review

Status: **approved to build by the Architect, 2026-12-28 (second review).** This is the
third version: the second held the seven corrections of the first review (section 9); this
one holds the four corrections and the answers of the second review (section 10). It covers
the ClamAV scan, the quarantine, the free-disk threshold, the administrator's decision, and
what migration 0037 holds. No further design round is planned.

It builds on, and does not repeat: [p22-p24-plan.md](p22-p24-plan.md), part P-23 (the flow,
"Upload is asynchronous", the gaps table, OPEN-28); the API contract in
[frontend-api-needs.md](frontend-api-needs.md), "Contracts access and upload (P-23)"; the
[deployment plan](deployment-plan.md).

Marks, as in the deployment plan: **[U]** a fact I did not check against the product's own
documentation or by running it; it must be checked before it is relied on. Synthetic data only.

## 1. The path of one uploaded file

```
browser ──POST /api/uploads──▶ API ──writes──▶ quarantine volume
                                │
                                └─ ingest.submit_upload: upload row (received), audit row
                                   answer 202

mover (new service, ingest side, login lease_mover)
   reads quarantine ──INSTREAM──▶ clamd (new container, no route out)
   clean:    copy to the store, ingest.store_upload: row "stored" + ONE job, delete from quarantine
   infected: delete from quarantine, ingest.reject_upload: row "rejected", reason "malware"
   scan not possible: leave the file, try again later (never "clean")

loader, Stage A0/A1/A2: the job is an ordinary job, with one difference (section 6.2):
   a version of an existing contract is loaded but NOT made current

administrator: sees the upload, confirms, corrects or rejects (section 6)
```

Who can touch what:

| Service | Quarantine | Store | Network | Database role |
|---|---|---|---|---|
| API | write (new) | read-only, as today | as today | `lease_app` |
| mover (new) | read, delete | write | database, clamd; no route out | `lease_mover` (new; three functions, no table grant) |
| clamd (new) | none: the bytes arrive over the socket | none | the scan network only; no route out | none |
| loader, Stage A | none | read-only, as today | as today | as today |

The API never gains write access to the store, never parses the file, and never talks to
clamd. clamd never sees a volume with contracts and has no credentials. No container gets a
new route out: the signatures are downloaded by the host (section 3.1).

## 2. Quarantine and the request

### 2.1 The volume

- **A volume of its own**, `lease-rag-quarantine`, mounted read-write into the API and the
  mover and nowhere else. The API's root file system stays read-only. Mount options
  `noexec,nosuid,nodev` where the volume driver allows them [U for the local driver].
- **Names are generated.** The upload ID (a UUID made by the server) is the file name. The
  client's file name is never part of a path; it is used once, for the showroom suggestion of
  P-22, after its normalization.
- **Ownership.** API, ingest and embedder images all run as `10001:10001` today, so the mover
  can read what the API wrote. Files are created `0600`.
- **Never backed up** (section 2.5).

### 2.2 The request: no database connection while the body is read

**The current request structure cannot do this as it is.** Every route today gets its
transaction from the `Requirement` dependency (`api/deps.py`), which opens the user's
transaction, checks the session, the permission and the rate limit, and keeps that
transaction open until the handler returns. A handler that reads a 20 MB body would hold one
of the pool's 10 connections for the whole read. The upload route therefore needs a second
form of the dependency, which is new code and a change to the test that pins how routes bind
it (`tests/unit/test_access_declarations.py`):

1. **Transaction A, short.** Session, active user, permission `contract:upload`, the API rate
   limit, and the limits that need no body: the user's daily count, the quarantine cap
   against the declared `Content-Length`, the cap on unfinished uploads, the age of the oldest
   waiting file (3.4), free disk (4). One read-only function, `ingest.upload_admission()`.
   A refusal is audited here. The transaction is **committed and the connection returned**
   before a byte of the file is read.
2. **The body, with no connection held.** The API reads the request as a stream with the
   streaming parser of `python-multipart` (approved, pinned with hashes; the framework's own
   form handling is not used, because it writes a temporary file outside the quarantine and
   has no byte limit of its own). It writes `<upload_id>.part`, stops at 20 MB plus one byte
   (`413`), checks that the first five bytes are `%PDF-` before it writes anything (`415`),
   and computes the SHA-256 while it writes. The request never holds the file in memory, and
   no temporary file is written outside the quarantine volume.
3. **Transaction B, short, checks everything again.** The session cookie is resolved again
   and must give the same user; the principal is loaded again; then
   `ingest.submit_upload(...)` checks, as the user and from the database only: the
   permission, the city or the target (OPEN-31), the daily limit, the quarantine cap with the
   real size, the unfinished cap, and the caller's own duplicate (2.4). Nothing decided in
   transaction A is trusted: a user deactivated, a permission revoked or a limit reached
   while the body was read is refused here. It writes the upload row and the audit row.
4. Only after transaction B is committed is the file renamed to `<upload_id>`. On any refusal
   the `.part` file is deleted. The mover ignores `.part` files.

`kind`, `city_id` and `contract_id` are parts of the body, so the city and the target can be
checked only in transaction B. Their `404` therefore comes after the file was read; the file
is deleted and nothing is stored.

**Limits kept from the first version**, because the body is still read by the API process:

- at most 4 uploads being read at once in total and 2 a user (the others get `429`,
  `upload_limit`). The count is held in the API process; with more than one API process it is
  a limit per process [U: the production file starts one API process; to be confirmed];
- the body must be complete within 60 seconds; after that the request is refused with
  `408`, `upload_timeout`, and the `.part` file is deleted;
- the production proxy buffers the request body and caps it at 21 MB, so the API reads from
  the proxy at local speed. The proxy settings belong to the deployment plan and are a check
  before go-live.

### 2.3 Cleaning

The mover, on every pass; counts only, no names, in the log:

- a `.part` file older than 15 minutes: deleted (the request died);
- a complete file with no upload row, older than 15 minutes: deleted (transaction B failed
  after the write);
- an upload row `received` whose file is missing for 15 minutes: `rejected`,
  **`upload_again`**. The file is gone and it was not the uploader's fault; the only way
  forward is a new upload, and the code says so.

**`upload_again` is a new reason code** (closed list of the contract): "not the file's fault;
the file is no longer held; upload it again". It differs from `try_again_later`, which means
"do not upload again; an administrator runs it again" and is used only while the file is
still held. Every place where the file is gone uses `upload_again`: the rule above, the
24-hour wait of 3.4, a file that does not match its row (3.2, step 1), and the restore of
2.5. An upload rejected with `upload_again` does not count against the user's daily limit.

### 2.4 Duplicates

The first version said "`200` with the earlier upload in whatever state"; that would refuse a
retry for ever. Corrected rule. "The same file" means the same SHA-256.

**The caller's own earlier upload of the same file, same kind and same target** answers `200`
with that upload, and nothing is stored, only while that earlier upload **counts**:

| The earlier upload is | Counts? | Why |
|---|---|---|
| not rejected (`queued`, `processing`, `awaiting_confirmation`, `confirmed`) | yes | the file is in the system |
| rejected, `try_again_later` | yes | the file is still held; an administrator runs it again |
| rejected for the file itself: `not_a_pdf`, `encrypted`, `too_many_pages`, `too_large`, `damaged`, `malware`, `no_readable_text`, `page_image_too_large` | yes, for **7 days** after the rejection | the same bytes fail the same way, and the user sees why at once, without a job. After 7 days it may be tried again, because signatures and limits change (proposed number) |
| rejected, `upload_again` | **never** | the user was told to upload again |
| rejected, `rejected_by_admin` | **never** | the administrator may have rejected a wrong kind or target and asked for a new upload (6.4) |
| rejected, `duplicate` | **never** | what it duplicated may be gone since |

When several earlier uploads count, the newest is answered. A lock on (user, hash) inside
`ingest.submit_upload` stops two requests at the same moment from both being new.

**Any other duplicate** is accepted (`202`) and decided when the mover stores it, inside
`ingest.store_upload`, under a lock on the hash so that two uploads cannot both pass. It
becomes `rejected`, `duplicate` when the same file:

- is a document that was **not rejected** (5, `rejected_at`), any version, current or not,
  **whether its contract is archived or not** (second review: an archived contract's file
  still counts; only a rejection by an administrator frees the bytes); or
- belongs to an upload of **another user**, or of the same user for another kind or target,
  that is not rejected, or is rejected with `try_again_later`.

A **rejected** upload of another user never counts, whatever its reason: one user's failed
upload must not block another's, and must not be visible to them through a `duplicate`
answer. As in the contract, `duplicate` names neither the contract nor the user.

**The same rule in the database (second review).** Until 0037 `app.contract_documents` had
`UNIQUE (content_sha256)`, so the document of a rejected upload would have blocked the same
bytes for ever, against the table above and against 6.4. From 0037 on:

- a document that an administrator rejected carries `rejected_at` and `rejected_by`
  (written by `authz.reject_upload`, for all three kinds);
- the constraint is replaced by a **unique index over the documents that are not rejected**:
  at most one live document a content, any number of rejected ones;
- every path that creates a document or a job follows it: the sync registration
  (`ingest._enqueue`) and `ingest.store_upload` look for a duplicate among the documents
  that are not rejected; `authz.request_reprocess` and `authz.request_page_image_backfill`
  never choose a rejected document; no path creates a job for one;
- the index "one open job a content" becomes **"one open job a document"**. With one live
  document a content and no new job for a rejected document it is the same rule, and a job
  that was still open on a document when it was rejected cannot block the job of the
  re-upload.

### 2.5 Backup and restore

The quarantine volume is **never backed up**, like the scratch volume: it holds unchecked
files for minutes. After a restore of the database, the upload rows that were `received` at
backup time have no file. The cleaning rule of 2.3 turns each of them into `rejected`,
`upload_again` on the mover's first passes (15 minutes), without any manual step. The restore
test checks it: after the restore, no upload stays `received` for more than 30 minutes. This
is added to the deployment plan (sections 8.1 and 8.3).

## 3. The scan (ClamAV, F-140)

### 3.1 What is added

- **One container, `clamd`**, from the official ClamAV image [U: exact name, tag and digest;
  the digest is written into `compose.yaml` before the image is pulled, as for every image].
  It listens on TCP 3310 on a new internal network `scan` that only the mover joins. No
  published port, no route out, read-only root file system, all capabilities dropped,
  `no-new-privileges`, a memory limit. It mounts one directory, the signature database,
  **read-only**.
- **Signatures: the host runs `freshclam`** (Architect, 2026-12-28), from the distribution's
  package, on a timer; it writes into one host directory that clamd mounts read-only. No
  container has a route out for signatures, and no second gateway is needed. **`freshclam`
  only, never a direct download of the files:** the signature network rate-limits and blocks
  clients that fetch the files in other ways. The host already may reach 443 for its own
  updates (deployment plan, 6.4) [U: the host names `freshclam` uses, for the egress rule].
  **In development** a one-shot updater container, started by hand, fills the same volume; it
  is not part of the stack that starts by default.
- **Signature load testing stays on** (`freshclam` loads the new files before it replaces the
  old ones, so a broken download never reaches clamd) [U: the option name, `TestDatabases`].
  That test loads the signatures a second time, on the host, outside any container limit.
- **`ConcurrentDatabaseReload no`** in clamd: during a reload it does not hold the old and the
  new signatures together, so its peak stays near its steady size; the price is that scans
  wait during the reload [U: the option name and that behaviour, for the version of the
  image]. The mover treats that as "scan not possible now" and tries again (3.2).
- **Licence:** ClamAV is GPL-2.0 [U: checked from memory only]. It runs as a separate program
  that we talk to over a socket; no ClamAV code is linked into ours. The mover speaks the
  `INSTREAM` command itself over a plain socket (a few lines; no client library, so no new
  Python dependency for the scan).
- **Memory.** ClamAV's documentation gives 3 GiB as the minimum (Architect, 2026-12-28). The
  limits of the deployment plan already sum to 12.4 GB of 16, so clamd does not fit beside
  them. **Planned: the VM at 24 GB** (about 9 USD a month more), unless the measurement shows
  it is not needed. **The project lead decides the cost.** To be measured in the sandbox
  before the limit is fixed: clamd idle, clamd during a reload with the setting above, and
  `freshclam` on the host during its load test.

### 3.2 What the mover does with one file

The mover learns what to expect from one read function, `ingest.received_uploads()`: the ID,
SHA-256, size and time of every upload in `received`, and nothing else (no uploader, no file
name, no city). It compares that list with the quarantine directory.

1. It checks the size on disk and the SHA-256 against the upload row. A file that does not
   match its row is not scanned and not stored: `rejected`, `upload_again`, deleted (our copy
   is wrong, not the user's file).
2. It asks clamd for its version and signature date. If clamd does not answer, or the
   signatures are older than 7 days: **no scan, no move.** The file stays where it is and the
   upload stays `queued`. See 3.4.
3. It streams the file to clamd (`INSTREAM`), with a timeout of 120 seconds.
4. The answer decides:

| clamd says | Upload | File | Audit |
|---|---|---|---|
| clean | goes on to the store (step 5) | | `upload.scan`, `ok`, engine and signature date |
| a signature matched | `rejected`, `malware` | deleted from quarantine | `upload.scan`, `rejected`, `malware`, the signature's name (a code of the scanner, not text of the file) |
| a limit of the scanner was passed (size, recursion, files in an archive) | `rejected`, `damaged` | deleted | `upload.scan`, `rejected`, `scan_limit` |
| an error, a timeout, a broken connection, a reload in progress | unchanged; tried again on a later pass | stays | none until it is final |

5. A clean file is copied into the store as `<sha256>.pdf` (the name the loader reads; see
   section 11) through a temporary name and a
   rename, then `ingest.store_upload` decides the duplicate rule of 2.4, marks the upload
   `stored` and creates its one job in the same transaction, then the quarantine copy is
   deleted. A crash between any two of these steps is repaired by the next pass: the copy is
   repeated (same name, same bytes), a row that is already `stored` only has its quarantine
   file removed. A row rejected as `duplicate` keeps the store copy: under that name it is
   the file of the document that already exists (section 11).

The uploader is told `malware` and nothing else: not the signature's name, not the engine.

### 3.3 Scanner settings

- Stream and file limits just above our own (25 MB), so that our 20 MB limit is the one that
  decides; scanning of PDFs on; a matched limit is an alert, not a silent pass
  (`AlertExceedsMax`) [U: option names of the current version].
- Encrypted documents are **not** reported as malware by the scanner; Stage A0 already
  rejects an encrypted PDF with its own reason (`encrypted`).
- No on-access scanning, no scanning of any volume: clamd sees only bytes sent to it.

### 3.4 When the scan cannot run: fail closed

- A file is never moved to the store without a clean answer. There is no "scan later".
- While clamd is down or its signatures are too old, accepted uploads wait as `queued`. If an
  upload has waited **24 hours** it becomes `rejected`, **`upload_again`**, and its file is
  deleted; administrators see the count.
- Admission: when the oldest waiting file is older than **30 minutes**, new uploads get
  `429`, `upload_limit` (the quarantine would only fill up).
- Two alarms for the monitoring of the deployment plan (section 11): clamd not answering for
  10 minutes; signatures older than 3 days. Both are numbers, no file names.
- The three numbers (7 days, 24 hours, 30 minutes) are accepted (Architect, 2026-12-28).
- **An error that is not about one file blocks the pass and counts against no file**
  (Architect, 2026-12-29; before it, a missing privilege made three passes reject every
  waiting upload as `upload_again`). The mover sorts an error by its class, never by its
  text:

  | Error | The mover |
  |---|---|
  | Database: the login, a missing privilege or object, the server's resources, a timeout or an operator's stop, a system error (SQLSTATE classes 25, 28, 3D, 3F, 42, 53, 54, 57, 58, F0) | blocks the pass, `database_error` |
  | Quarantine: no permission, read-only, no room, no file handles, no memory | blocks the pass, `quarantine_error` |
  | Database: a data error (classes 22 and 23) | counts against the file |
  | Database: any other class | counts against the file only if the database answered for another file in the same pass and the pass was not blocked by the database or the quarantine; otherwise the file waits and the pass is blocked, `database_error` |
  | Any other error reading the quarantine file | counts against the file |
  | The store cannot be written | blocks the pass, `store_error` (as before) |

  A pass blocked by `database_error` or `quarantine_error` **rejects nothing and removes
  nothing, however long it lasts**: the 24-hour rule above does not apply, because the
  rejection itself needs the database and the files are not at fault. Admission closes
  after 30 minutes as for any waiting file. A file counted three times ends as
  `upload_again`, as before.
- A third alarm for the monitoring list: **the mover is blocked** (its pass line is a
  warning and names `blocked=` with the reason) for 10 minutes. Without it a blocked mover
  is seen only when uploads are refused.

### 3.5 Development and tests

**Decision of the project lead, 2026-12-28: the real ClamAV is postponed.** The mover, the
`clamd` service and its configuration stay as built, in a profile that does not start by
default. The image was not pulled and the service never ran. The development stack runs with
`LEASE_UPLOAD_SCAN=off`. F-140 stays open and stays a go-live blocker: **no real contract is
uploaded before the real scan has passed.** Not verified until then: that the container
starts as configured (read-only root, the user `clamav`, `docker/clamav/clamd.conf`), its
health check, the EICAR test, the memory numbers of 3.1, the behaviour during a signature
reload, and the start in CI.


- The setting `LEASE_UPLOAD_SCAN` is `clamd` or `off`. **`off` is accepted only with
  `LEASE_ENVIRONMENT=development`; anywhere else the mover refuses to start**, the same way
  the API refuses `LEASE_DEV_AUTH`. With `off` every audit row of a scan says `skipped`, so a
  database can always be told apart from one that was scanned.
- Unit tests use a fake clamd (a socket that answers the four cases). The real container is
  tested in CI once, with the EICAR test string inside a PDF wrapper and as a bare file
  [U: that the official image can start in CI without a signature download, or how long the
  download takes]. No real malware is ever stored in the repository.
- Stage A stays as it is: the scan is an extra control, not a replacement for the sandboxes.
  A PDF that no signature knows is still parsed only without network and without credentials.

### 3.6 What the scan does not cover

- **The folder-sync path.** F-140 names uploaded *and synced* files. Sync writes into the
  store through `lease_fetch` today, without a scan. This design scans uploads only. Sync is
  optional and waits for IT (OPEN-17, OPEN-18); before it is used with real data it must go
  through the same mover step.
- **Files already in the store.** A one-time scan of the store before real data is a
  separate, small task (the mover's scan function over a list).
- **F-140 stays open for both** (Architect, 2026-12-28) until they are done.
- A new, unknown malicious PDF. That is what the sandboxes and the fact that no user ever
  receives the original file are for (users see page pictures made in the sandbox).

## 4. Free disk space

### 4.1 The numbers

The deployment plan has one 100 GB volume for everything: about 15 GB system and images, up
to 30 GB database with page pictures, up to 20 GB originals, about 1 GB scratch a job, and an
alarm at 80 % used.

What one accepted upload can still consume after its `202`, in the worst case the limits
allow: 20 MB in quarantine, 20 MB in the store, and page pictures in the database of up to
100 pages × 4 MB = 400 MB. Typical, from the measurement for OPEN-30: about 17 MB of pictures
a contract.

### 4.2 Decided (Architect, 2026-12-28)

- **Stop accepting uploads when less than 20 GB is free** on the file system that holds the
  quarantine (the first version proposed 15; scratch, the database's write-ahead log and the
  logs were not in that sum). Answer `429`, `upload_limit`, `Retry-After: 3600`, nothing
  stored; the body does not say which limit it was, as the contract requires. Audited with
  its own internal reason (`disk_space`), so an administrator can tell the limits apart.
- **The stop is a setting**, `LEASE_UPLOAD_MIN_FREE_GB`, default 20. With
  `LEASE_ENVIRONMENT=production` the API and the mover **refuse to start with a lower
  value**; development may lower it (a laptop's disk).
- **At most 30 uploads not finished** (received, or job queued or running). 30 unfinished ×
  420 MB + 2 GB of quarantine is 14.6 GB, under the stop, so what was already accepted can
  always be finished after admission stops, with room for scratch, the log and the logs.
- **Warn at 25 GB free**: a number for the monitoring of section 11. The 80 % alarm of the
  plan fires at 20 GB free on a 100 GB volume, which is now the stop itself; the warning
  comes before it.
- **How it is measured:** the API asks the operating system for the free space of the
  quarantine mount (`statvfs`), at most once every 10 seconds. It needs no new privilege and
  no new mount. If the question fails, the answer is "no space": uploads are refused.
- The mover checks the same number before it copies into the store; under the threshold it
  waits (the upload stays `queued`).
- **What this does not protect:** the database's own growth from sync or reprocessing, and
  a disk that is filled by something else (logs, images). The 80 % alarm is for those.

### 4.3 A condition that must hold, to be checked on the machine

The threshold only means something if quarantine, store and database are on the **same**
file system, as in the plan (one volume) and in development (Docker's volumes on one disk).
If the deployment ever puts the database on a second volume, the API cannot see its free
space, and the stop must then come from a number the mover or a host script writes into the
database. That is not designed here.

## 5. Migration 0037 (additive), for the security review

| Object | What |
|---|---|
| `app.uploads` | ID, uploader, suggested city, kind, target, SHA-256, size, status (`received`, `stored`, `rejected`), job, reason code, showroom suggestion, document, time; and for the decision of section 6: decided by, decided at, the administrator's reason code. `ENABLE` and `FORCE` row level security. **Read: the caller's own rows, and nothing else.** `contract:read_details` and `contract:read_all` open no row; administrators read uploads only through the functions of section 6. No insert, update or delete for `lease_app`. An index for every foreign key, for `(uploaded_by, created_at)` and for `(sha256)` (the duplicate rule) |
| `app.contract_documents.awaiting_decision` | A mark on a version that an upload brought to an existing contract. While it is set the version cannot be current, whoever writes: a **check constraint** on the row (`NOT (is_current AND awaiting_decision)`), stronger than the trigger rule the second version proposed. Only `authz.accept_upload` clears it |
| `app.contract_documents.rejected_at`, `rejected_by` | Set together by `authz.reject_upload`, for `new`, `renewal` and `version`; never cleared. A rejected document can never be current: a check constraint (`NOT (is_current AND rejected_at IS NOT NULL)`). `rejected_by` is a foreign key to the user, with its index |
| `contract_documents_content_sha256_key` → `contract_documents_live_sha256_key` | **The constraint `UNIQUE (content_sha256)` is dropped** and replaced by a unique index on `(content_sha256) WHERE rejected_at IS NULL` (2.4). No row is deleted |
| `ingestion_jobs_open_sha256_key` → `ingestion_jobs_open_document_key` | **The index is dropped** and replaced by a unique index on `(document_id)` for open jobs (2.4) |
| `ingest._enqueue`, `authz.request_reprocess`, `authz.request_page_image_backfill` | Restated (`CREATE OR REPLACE`, same arguments) to follow the rule of 2.4: duplicates among live documents only; a rejected document is never chosen; the open-job test is by document. Re-processing takes the highest version that is not rejected |
| `ingestion_jobs.kind` | The check gains `upload` (accepted). The old check is dropped and a wider one added |
| **File name** | `0037_uploads.destructive.sql`: it drops one constraint, one index and one check and deletes no data. **For the lead's approval, listed in the pull request:** the three drops above |
| `ingest.upload_admission()` | Called by the API as the user, read-only (transaction A of 2.2): permission, daily limit, quarantine cap, unfinished cap, oldest waiting file. Returns `ok` or a refusal code |
| `ingest.submit_upload(...)` | Called by the API as the user (transaction B). Checks everything again: `contract:upload`, the city or the target by the rules of OPEN-31, every limit. Same `404` for every target or city that is unknown, unreadable, outside the uploader's cities, unconfirmed or archived. Writes the upload row and the audit row. Returns the new upload ID, or the caller's earlier upload that counts (2.4) |
| `ingest.received_uploads()` | **The mover's one read function:** ID, SHA-256, size and time of the uploads in `received`. No other column, no other status |
| `ingest.store_upload(id)`, `ingest.reject_upload(id, reason)` | Called by the mover only. The first decides `duplicate`, else marks `stored` and creates the one job through the existing internal enqueue path; the second marks `rejected` with a code of the closed list. Both refuse an upload that is not `received` |
| `authz.list_uploads(...)`, `authz.get_upload(id)` | The uploader's five states and the reason code, derived from the upload row, its job and its contract; own uploads only; an upload of someone else, an unknown ID and a malformed ID are the same `404` |
| `authz.list_upload_decisions(...)`, `authz.get_upload_decision(id)`, `authz.accept_upload(...)`, `authz.reject_upload(...)` | The administrator's side, section 6. The item carries the document's ID for the API only (never sent to the browser): the page picture and the readings of the uploaded document are then read by the API **as the caller, under row level security**, by that ID |
| Role `lease_mover` | A new login (accepted). `EXECUTE` on `ingest.received_uploads`, `ingest.store_upload`, `ingest.reject_upload`, and nothing else: **no table grant**, no other function. Its password is one more secret of the deployment plan (section 7) |
| Renewed contracts, once per statement | Decided by the Architect, 2026-12-27: one set-returning `authz` function that gives the renewed contracts among those the caller can read, with the access rule of `authz.is_renewed`. Used by the admin table, the reader list and every list that calls `authz.is_renewed` per row. A test that both functions agree for every kind of user; the table measured again, target p95 under 500 ms |

No new permission (section 6.1).

**The closed list of reason codes** becomes: `not_a_pdf`, `encrypted`, `too_many_pages`,
`too_large`, `damaged`, `malware`, `no_readable_text`, `duplicate`, `rejected_by_admin`,
`try_again_later`, and two new ones: **`upload_again`** (2.3) and
**`page_image_too_large`** (the internal class `a1_page_image_too_large`: the document needs
a new scan at a lower resolution or a smaller page size; uploading the same file again does
not help).

## 6. The administrator's decision

The first version left this out. Nothing an upload brings is visible to readers, and no
version becomes current, before an administrator decides.

### 6.1 Permission

`contract:assign_city`, the permission that confirms a waiting contract today. No new
permission: deciding an upload is the same act as confirming a contract that sync brought,
and the people who hold it are the same. The uploader's name is shown to its holders only.
A caller without it gets `403` on every route below (audited), as on the existing queue.

### 6.2 When a version becomes current

| Kind | What the loader does | What readers see before the decision | What makes it visible |
|---|---|---|---|
| `new` | As today for a contract that sync brings: a new contract in the reserved city with a provisional number; its one document is its current version | Nothing: the contract is in the reserved city, readable only by holders of `contract:assign_city` | The existing confirmation (city, number, terms) |
| `renewal` | The same as `new`. The proposed link to the target is kept on the upload row only; no link exists yet | Nothing, and the target contract is unchanged (not shown as renewed) | The existing confirmation, with the renewal link |
| `version` | The document is loaded as the next version of the target contract with `awaiting_decision` set. **The loader does not retire the current version and does not make this one current.** A re-processing of it does not either | The target contract exactly as before: its current version, its text, its page pictures, its search results; and `newer_version_pending: true` (below) | `authz.accept_upload`, and nothing else |

So: **a version of an existing contract never becomes current before the administrator's
decision.** For `new` and `renewal` the document is current inside a contract that no reader
can read; that is how the confirmation screen shows its pages today, and it does not change.
The rule for `version` is enforced in the database (two check constraints on the document
row, section 5), not only in the loader, so a later code path cannot promote the version by
mistake. To be proven by a test: every reader query (list, page, search, chat tools, page
pictures) reads the current version only [U until that test exists].

**Re-processing and the page-picture backfill (second review).** Neither can make a waiting
or a rejected version current: the loader's two statements (retire the lower version; become
current) skip a document that waits or is rejected, and the check constraints refuse it for
any other writer. A waiting version may be processed again (it stays waiting, with its new
run); a rejected document gets no new job at all. Rejecting a `new` or `renewal` also takes
the current mark off its document, so that "a rejected document is never current" holds for
every kind: the archived contract then has no current version, and if it is ever unarchived
it cannot be confirmed (`no_page_images`).

**`newer_version_pending` (second review).** It is `true` when the contract has a version
with a higher number than its current one **that is not rejected**. A waiting version raises
it (readers learn that a newer file exists, and nothing else); a rejected version never does.
The same condition in all four statements that derive it: the contract page, the search
result, the admin contracts table, and the state `pending` of the version list. The version
list gains two states for its holders (`contract:assign_city`): `awaiting_decision` and
`rejected`.

**Two waiting versions of one contract (second review).** Each upload takes the next number
when it is stored, so two can wait together, say 2 and 3 over the current 1.

- Accepting 2 first makes 2 current; 3 still waits and can be accepted after it.
- Accepting 3 first makes 3 current. **Version 2 is then lower than the current version and
  can never be accepted:** `accept` answers `409`. Nothing is decided for the administrator
  automatically: the upload stays in the queue as waiting, its item shows `current_version`
  above `document.version`, and the only action left is to reject it (reason `superseded`).
  Until then it raises no `newer_version_pending` (its number is not higher).
- `accept` refuses, with the same `409`, any version that is not higher than the current
  one, whatever `current_version` the body carries.

### 6.3 Routes

All: session, trusted `Origin` on `POST`, permission `contract:assign_city`, the common
rules of the contract (one `404` for unknown, unreadable and malformed; `422` for unknown
fields or query parameters and malformed values).

**`GET /api/admin/uploads`** — the uploads waiting for a decision. Query: `state` =
`awaiting_confirmation` (default) or `all`; `limit` 1 to 100, default 20; `cursor`. Oldest
first for the default, newest first for `all`. Response `{"items": [...], "next_cursor"}`.
Only uploads whose target (if any) the caller can read are listed.

**`GET /api/admin/uploads/{id}`** — one item; `404` for unknown, malformed, or a target the
caller cannot read. Reading one item of kind `version` whose document is loaded is audited as
a read of the contract (it returns readings of the document).

| Key of an item | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `kind` | `new` / `version` / `renewal` | What the uploader proposed |
| `state` | one code | The five states of the uploader's item |
| `reason_code` | one code or `null` | When `rejected` |
| `created_at` | date-time | |
| `uploader` | `{id, display_name}` | Who uploaded |
| `city` | `{id, code, name, name_ar}` | The suggested city (`new`), or the target's city |
| `showroom_suggested` | text or `null` | |
| `target` | `{contract_id, contract_number, city}` or `null` | For `version` and `renewal`: the contract the uploader chose |
| `contract_id` | UUID or `null` | The contract that holds the uploaded document, once it is loaded: the waiting contract for `new` and `renewal` (the key of the existing confirmation routes), the target for `version` |
| `document` | `{version, page_count, has_page_images}` or `null` | The loaded document. `has_page_images`: every page has its picture (`accept` needs it) |
| `current_version` | number or `null` | For `version`: the version of the target that is current now (0 while none) |
| `readings` | object or `null` | **One item only (not in the list), `version` only, once loaded.** What the uploaded version reads, in the shape of `readings` of `GET /api/admin/contracts/{id}/terms`: the keys `start_date`, `end_date`, `annual_rent`, `start_hijri`, `end_hijri`, each `{value, page, confidence}` or `null`. `page` is a page of the uploaded document (the image route below) |
| `confirmed` | the terms object or `null` | **One item only, `version` only.** The target's confirmed terms, as `confirmed` of the same route, to show beside the readings |
| `showroom` | `{name, suggested}` or `null` | **One item only, `version` only.** `name`: the target's showroom name; `suggested`: what the uploaded file's name suggests |
| `decision` | `{by: {id, display_name}, at, reason}` or `null` | Set after an acceptance or a rejection through the routes below |

No file name, no hash, no store key, no job details.

**`GET /api/admin/uploads/{id}/pages/{n}/image`** (second review) — the picture of page `n`
of **the uploaded document**, whether it is current or not: the administrator must see what
is being accepted, and the reader route serves the current document only. Same permission
(`contract:assign_city`), same `404` for an unknown or malformed upload or page, a target the
caller cannot read, a document that is not loaded, and a picture that is not stored. The
picture is read as the caller under row level security. `image/png`, `Cache-Control: private,
no-store`, **audited as a read of the contract** (`contract.page_image`, with the upload).
For `new` and `renewal` it serves the same picture as the existing contract route.

**Confirming.**

- `new` and `renewal`: the **existing** route, `POST /api/admin/pending/{contract_id}/confirm`,
  with its body unchanged (city, number, terms, showroom, and the renewal link as today).
  The screen fills the city from `city` and, for a renewal, the link from `target`. The
  upload's state follows the contract: it becomes `confirmed` when the contract is.
- `version`: **`POST /api/admin/uploads/{id}/accept`**, body `{"current_version": n}`: the
  version the administrator saw as current. `204`. In one transaction, under the promotion
  lock the loader uses: clear `awaiting_decision`, retire the lower current version, make
  this one current, record the decision. The contract's confirmation then shows
  `needs_review` by the existing rule when the new version reads different terms.
  **Refused with `409`, `no_page_images`, while any page of that document has no picture**
  (the code of the confirmation routes: nothing is accepted that could not be seen).

**Rejecting.** **`POST /api/admin/uploads/{id}/reject`**, body `{"reason": code}` with one of
`wrong_document`, `wrong_target`, `wrong_kind`, `unreadable`, `superseded`, `other` (a closed list; no free
text, so nothing personal reaches the audit log). `204`. The upload becomes `rejected`,
`rejected_by_admin`; the uploader sees that code only, never the administrator's reason or
name. Nothing is deleted (OPEN-5). For all three kinds the document is marked rejected (time
and actor, section 5): it can never become current, and its bytes may be uploaded again
(2.4). For `new` and `renewal` the waiting contract is also archived in the same transaction
(the rule of `authz.archive_contract`), so it leaves the queue. The stored file stays.

| Answer of accept and reject | When |
|---|---|
| `204` | Done |
| `403` | No `contract:assign_city` (audited) |
| `404` | Unknown or malformed ID; a target the caller cannot read; accept on a `new` or `renewal` |
| `409`, `conflict` | The upload does not wait for a decision (not loaded yet, already decided, already confirmed); or `current_version` is not the current one any more; or (accept) the uploaded version is not higher than the current one |
| `409`, `no_page_images` | Accept only: a page of the uploaded document has no picture |
| `422` | Unknown body field, an unknown reason, a `current_version` that is not a whole number |

### 6.4 Changing a wrong proposal

| Wrong | How it is corrected |
|---|---|
| The suggested city (`new`, `renewal`) | The administrator chooses another city in the confirmation, as today. The suggestion was never an access decision |
| The number, the terms, the showroom name | The confirmation, as today |
| The renewal target, or a `new` that is really a renewal, or a `renewal` that is not one | The confirmation: the administrator sets another link, sets one, or sets none |
| The target of a `version`; or a `version` that is really a new contract; or a `new` or `renewal` that is really a version | **Reject** (`wrong_target` or `wrong_kind`) and upload again with the right choice. The document's pages, chunks and embeddings carry the contract's ID and its access rule; moving them to another contract is a new ingestion, not an edit. An upload rejected by an administrator never counts as a duplicate (2.4), so the new upload is accepted; the administrator holds `contract:upload` and can do it without the uploader |

### 6.5 Audit

Written by the functions, never by the route: `upload.accept` and `upload.reject`, with the
actor, the upload, the contract, the outcome and (for a rejection) the reason code; a refused
call is `denied` with its reason. The confirmation of a `new` or `renewal` writes the rows it
writes today. No file name and no text of the document in any of them.

### 6.6 What changes in the uploader's item

`state` is derived as in the plan, with two precise rules: `confirmed` is the contract's
confirmation (`new`, `renewal`) or the acceptance (`version`); `rejected` with
`rejected_by_admin` is the route of 6.3. `contract_id` of the uploader's item stays hidden
until the decision and while the caller cannot read the contract.

## 7. Questions, answered by the Architect (2026-12-28, second review)

1. **May an administrator decide their own upload?** **Yes**, audited as proposed: the audit
   row of the decision carries `own_upload: true` when the decider is the uploader.
2. **7 days** for a file-fault rejection to count as a duplicate (2.4): **accepted.**
3. **The 24 GB machine** (3.1): **the project lead decides after the measurement.**
4. **API processes** (2.2): **accepted: one API process.** The in-flight limit is held in
   that process; a second process would need the limit in the database.

## 8. Order of work, once approved

1. Migration `0037_uploads.destructive.sql` with its database tests (every refusal, RLS of `app.uploads`: own rows
   only, also for holders of `contract:read_details` and `contract:read_all`; the same `404`
   body; mass assignment on the form values; the duplicate table of 2.4 row by row; a version
   that cannot become current before its acceptance; `lease_mover` can call its three
   functions and read no table), and the renewed-contracts function with its measurement.
2. The second form of the request dependency (2.2), then the upload route with the streaming
   reader, the limits and the read routes; a test that no pool connection is held while a
   slow body is read.
3. The administrator's routes of section 6.
4. The mover with the fake scanner; then the clamd container, its digest, the EICAR test, the
   memory measurements of 3.1.
5. The end-to-end test on the compose stack with a synthetic PDF, and the restore case of 2.5.
6. The load test of the plan stays a separate step before real data.

Not in this pull request: the frontend screens; the folder-sync scan; the one-time scan of the
store; any change to the deployment package.

## 9. Review of 2026-12-28: what changed

| Point of the review | Where |
|---|---|
| 1. `upload_again` when the file is gone | 2.3, 3.2 step 1, 3.4, 2.5, the code list in 5 |
| 2. Which earlier uploads count as a duplicate | 2.4 |
| 3. The administrator's decision; when a version becomes current | 6 |
| 4. One narrow read function for the mover; no table grant | 3.2, 5 |
| 5. No database connection while the body is read | 2.2 (the current structure cannot; a second form of the dependency is needed) |
| 6. RLS of `app.uploads`: own rows only | 5, 6.1 |
| 7. Quarantine never backed up; after a restore `upload_again` | 2.5, deployment plan 8.1 and 8.3 |
| Q1 job created by the mover; Q2 login `lease_mover` | accepted: 1, 5 |
| Q3 clamd memory | 3.1 |
| Q4 signatures by the host's `freshclam` | 3.1 |
| Q5 thresholds | 4.2, 3.4 |
| Q6 `python-multipart` | 2.2 |
| Q7 in-flight and time limits; the wider check on the job kind | 2.2, 5 |
| F-140 | stays open for sync and for files already in the store: 3.6 |

## 10. Second review of 2026-12-28: what changed

Approved to build with four corrections; they are written in above.

| Point of the second review | Where |
|---|---|
| 1. A rejected document must not block its bytes: `rejected_at` and `rejected_by` on the document for all three kinds; unique index over documents that are not rejected; every enqueue path and the open-job index follow it; `.destructive.sql`; an archived contract's file still counts as a duplicate | 2.4, 5, 6.3 (rejecting) |
| 2. The administrator sees what is accepted: `GET /api/admin/uploads/{id}/pages/{n}/image`, the version's readings beside the confirmed values, `no_page_images` on accept | 6.3 |
| 3. `newer_version_pending`: never raised by a rejected version, raised by a waiting one, in all four statements | 6.2 |
| 4. Two waiting versions; `409` for a version that is not higher than the current one; re-processing and backfill never make a waiting or rejected version current | 6.2, 6.3 |
| Section 7 | answered: 7 |

Choices made while writing the corrections in, for the Architect to see:

- **Check constraints instead of a wider guard trigger** for "waiting or rejected is never
  current": they hold for every writer and every statement, not only for an update of the
  current run.
- **The open-job index is by document**, not by content (2.4).
- **Rejecting a `new` or `renewal` takes the current mark off its document** (6.2).
- **A lower waiting version is not rejected automatically**; the administrator rejects it,
  with the new reason `superseded` (6.2).
- **The provisional number of an uploaded `new` or `renewal` comes from the upload's ID**
  (`DOC-` and 16 hex digits), not from the content hash as in the sync path: after a
  rejection the same bytes make a second contract, and the contract number is unique.
- **`readings` and `confirmed` are in the single item only**, and reading it is audited.


## 11. As built (2026-12-28): where the code differs from the text above

The four corrections of section 10 are built as written. These points were settled while
building; where they differ from an earlier section, this section counts.

| Point | Built |
|---|---|
| Name in the store (3.2 step 5) | `<sha256>.pdf`, not `<upload_id>.pdf`: the loader reads `store/<sha256>.pdf`, as for every document. Two uploads of the same bytes are the same file |
| Store copy of a duplicate (3.2 step 5) | Never deleted by the mover. With the name above, the copy of a duplicate IS the file of the existing document; removing it would break that document |
| Schema of the functions the API calls (2.2, 5) | `authz`, not `ingest`: `authz.upload_admission`, `authz.submit_upload`, `authz.list_uploads`, `authz.get_upload`, `authz.list_upload_decisions`, `authz.get_upload_decision`, `authz.accept_upload`, `authz.reject_upload`, `authz.renewed_contracts`. The schema `ingest` holds only what the mover calls: `ingest.received_uploads`, `ingest.store_upload`, `ingest.reject_upload` |
| The two transactions of 2.2 | Each is a short transaction of its own that resolves the session and checks the permission again (`Detached.transaction()`); the rate limit is counted once, by the first. No pool connection is held while the body is read (test with a slow body: 0 connections in use) |
| A document whose processing failed for the file itself | Its upload reads `rejected` at once (the state is derived). The document is marked rejected (`rejected_at`, `rejected_by` NULL: the system) when the same bytes arrive again, inside `ingest.store_upload`, so the 7 days of 2.4 run from the failure and the new upload is not blocked afterwards |
| A limit of the scanner (3.2) | Upload `rejected`, reason `damaged`; the audit row carries `scanner_code: scan_limit` |
| `Retry-After` of `POST /api/uploads` (4.3) | 3600 for disk space; 5 when too many bodies are being received; 60 for every other limit (the body never says which) |
| `Retry-After` of `GET /api/uploads` | 5 while an item of the page is `queued` or `processing`, else 30 |
| Job of an upload | Kind `upload`; one open job per document (index on `document_id`), which replaces the index on the content hash |
| One file that cannot be scanned (3.2, review of 2026-12-28) | A scan that ends without a verdict (timeout, dropped connection) is followed by a second status question. If clamd answers, only this file is skipped and the pass goes on; after 3 such scans of the same file it is rejected as `damaged` with `scanner_code: scan_failed`. Only a scanner that does not answer, signatures that are too old, a full disk or a store that cannot be written block the pass. An unexpected error of one file (I/O, a database error of its row) is skipped the same way and ends as `upload_again` after 3 tries; a lost database connection ends the process, which starts again. The count is kept in the mover's memory: a restart starts it again |
| `app.uploads` and the runtime role (5, 6.1) | No grant and no policy for `lease_app_rw`: a user's own uploads are read through `authz.list_uploads` and `authz.get_upload` only |
| `authz.request_reprocess` (6.3) | The highest version that is not rejected only when it has no current run (never loaded, or loaded without searchable text) or its last finished job failed (the `try_again_later` case); otherwise the current version; without a current version the highest one that is neither rejected nor waiting |
| Review of #88 (CodeRabbit, 2026-12-28) | One lock for the limits in `authz.submit_upload`, so two submissions at the same moment cannot both pass a limit. `authz.reject_upload` and `authz.accept_upload` lock the contract rows (the lock of the confirmation and of `authz.move_contract`) before they check access and state again. The system never rejects a document that is the current version: the same bytes are a duplicate of it. The scanner text in the audit row carries the signature date (`ClamAV 1.4.3/27500/2026-12-26`). A quarantine file that cannot be read while it is copied is that file's failure, not a blocked pass. A recorded upload keeps its file when the request is cancelled during the rename or its row cannot be shown. The body reader removes only a file it created, and cleans up off the event loop |
| Follow-ups of #88 (2026-12-29) | The mover's classes of errors (3.4). Stage A2 no longer answers `ocr_failed`: an OCR call that fails is `ocr_unavailable` (the environment, with evidence; tried again) or `ocr_error` (cause not known), and both read `try_again_later`. `a2_ocr_failed` stays in `app.upload_reason` for jobs that failed before. A page without readable text is read with no text and refused as `no_searchable_text`, which reads `no_readable_text` |
| clamd in compose (3.1) | Service `clamd`, image `clamav/clamav:1.5.5_base` pinned by digest, started by its own profile `scan` after `clamav-update` filled the signature volume. Its entrypoint is `clamd` itself with `docker/clamav/clamd.conf`, not the image's init script (which starts `freshclam` and changes owners as root). **Postponed (3.5): not pulled, never run.** A health check (`PING` over its port) is declared and equally untested |

Still open from section 8: the real clamd container (postponed, 3.5). Step 5 was run with
the scan off; its result is in the session note. The load test (step 6) was run on
2026-12-29 in the form the project lead asked for (30 uploads waiting, four bodies at once,
the contracts table and the chat tools at 1,000 contracts; synthetic data, one laptop, the
scan off); the numbers and what was not measured are in
[the session note](../handoff/fix-uploads-followups.md). The burst of 1,000 files, the
steady hour and the failure runs of the plan (p22-p24-plan.md) were not run.
