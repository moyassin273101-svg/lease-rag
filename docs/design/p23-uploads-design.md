# P-23, part 2: uploads — design for review

Status: **proposal, nothing built.** For the Architect (2026-12-27). It covers what the
Architect asked to see before any code: the ClamAV scan, the quarantine, and the free-disk
threshold. It also lists what migration 0037 would hold and the questions that need an answer.

It builds on, and does not repeat: [p22-p24-plan.md](p22-p24-plan.md), part P-23 (the flow,
"Upload is asynchronous", the gaps table, OPEN-28); the API contract in
[frontend-api-needs.md](frontend-api-needs.md), "Contracts access and upload (P-23)"; the
[deployment plan](deployment-plan.md). Where this document differs from them, it says so
under "Differences" and the difference is a question, not a decision.

Marks, as in the deployment plan: **[U]** a fact I did not check against the product's own
documentation or by running it; it must be checked before it is relied on. Synthetic data only.

## 1. The path of one uploaded file

```
browser ──POST /api/uploads──▶ API ──writes──▶ quarantine volume
                                │
                                └─ ingest.submit_upload: upload row (received), audit row
                                   answer 202

mover (new service, ingest side)
   reads quarantine ──INSTREAM──▶ clamd (new container, no route out)
   clean:    copy to the store, ingest.store_upload: row "stored" + ONE job, delete from quarantine
   infected: delete from quarantine, ingest.reject_upload: row "rejected", reason "malware"
   scan not possible: leave the file, try again later (never "clean")

loader, Stage A0/A1/A2: unchanged, the job is an ordinary job
```

Who can touch what:

| Service | Quarantine | Store | Network | Database role |
|---|---|---|---|---|
| API | write (new) | read-only, as today | as today | `lease_app` |
| mover (new) | read, delete | write | database, clamd; no route out | see question 2 |
| clamd (new) | none: the bytes arrive over the socket | none | the scan network only; no route out | none |
| signature updater (new, runs and exits) | none | none | out to the signature host on 443 only | none |
| loader, Stage A | none | read-only, as today | as today | as today |

The API never gains write access to the store, never parses the file, and never talks to
clamd. clamd never sees a volume with contracts and has no credentials.

## 2. Quarantine

- **A volume of its own**, `lease-rag-quarantine`, mounted read-write into the API and the
  mover and nowhere else. The API's root file system stays read-only. Mount options
  `noexec,nosuid,nodev` where the volume driver allows them [U for the local driver].
- **Names are generated.** The upload ID (a UUID made by the server) is the file name. The
  client's file name is never part of a path; it is used once, for the showroom suggestion of
  P-22, after its normalization.
- **Writing.** The API reads the request body as a stream and writes `<upload_id>.part`. It
  stops at 20 MB plus one byte (`413`), checks that the first five bytes are `%PDF-` before it
  writes anything (`415`), and computes the SHA-256 while it writes. It then calls
  `ingest.submit_upload` in the request's transaction. Only after that transaction is
  committed does it rename the file to `<upload_id>`. The mover ignores `.part` files.
- **The request never holds the file in memory**, and no temporary file is written outside
  the quarantine volume.
- **Ownership.** API, ingest and embedder images all run as `10001:10001` today, so the mover
  can read what the API wrote. Files are created `0600`.
- **Cleaning** (the mover, on every pass; counts only, no names, in the log):
  - a `.part` file older than 15 minutes: deleted (the request died);
  - a complete file with no upload row, older than 15 minutes: deleted (the transaction
    failed after the write);
  - an upload row `received` whose file is missing for 15 minutes: `rejected`,
    `try_again_later` (the file was lost, not the uploader's fault).
- **Cap, 2 GB** (OPEN-28, decision 4): the sum of sizes of uploads in `received`, kept in the
  database, checked in `ingest.submit_upload` under a lock so that two requests cannot both
  take the last space. The request's own size is known before the function is called. Over the
  cap: `429`, `upload_limit`, nothing stored (the `.part` file is deleted).
- **A slow or stalled upload must not hold a database connection.** The API holds one
  transaction per request, and the pool has 10 connections by default. Three controls:
  the production proxy buffers the request body and caps it at 21 MB, so the API reads from
  the proxy at local speed; the API allows at most 4 uploads in flight in total and 2 a user
  (the others get `429`, `upload_limit`); the body must be complete within 60 seconds.
  The proxy settings belong to the deployment plan and are a check before go-live.
- **Dependency, to be approved by name:** `python-multipart`. FastAPI needs it to read
  `multipart/form-data`; it is not installed today. It is used for its streaming parser only
  (the framework's own form handling writes a temporary file outside the quarantine and has
  no byte limit of its own, so the route reads the stream itself). If it is not approved, the
  alternative is a contract change: the file as the raw request body and the three small
  values as headers.

## 3. The scan (ClamAV, F-140)

### 3.1 What is added

- **One container, `clamd`**, from the official ClamAV image [U: exact name, tag and digest;
  the digest is written into `compose.yaml` before the image is pulled, as for every image].
  It listens on TCP 3310 on a new internal network `scan` that only the mover joins. No
  published port, no route out, read-only root file system, all capabilities dropped,
  `no-new-privileges`, a memory limit. It mounts one volume, the signature database,
  **read-only**.
- **One short-lived container, the signature updater**, from the same image, started by a
  timer (every 4 hours): it runs `freshclam` once and exits. It mounts the signature volume
  read-write. It is the only new thing with a route out, and only to the signature host on
  443 [U: the host names ClamAV's update uses today]. In production this goes through a gateway
  of the same kind as the model gateway of the deployment plan (section 6.3), with the same
  stated limit. clamd notices new signatures by itself (its periodic self-check) [U].
- **Licence:** ClamAV is GPL-2.0 [U: checked from memory only]. It runs as a separate program
  that we talk to over a socket; no ClamAV code is linked into ours. The mover speaks the
  `INSTREAM` command itself over a plain socket (a few lines; no client library, so no new
  Python dependency).
- **Memory:** clamd holds its signatures in memory, on the order of 1 to 2 GB [U: to be
  measured in the sandbox before the limit is fixed]. The deployment plan's memory table
  (section 3.2) has to be recomputed with it. **This is the main cost of the design** on a
  16 GB machine.

### 3.2 What the mover does with one file

1. It checks the size on disk and the SHA-256 against the upload row. A file that does not
   match its row is not scanned and not stored: `rejected`, `damaged`, deleted.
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
| an error, a timeout, a broken connection | unchanged; tried again on a later pass | stays | none until it is final |

5. A clean file is copied into the store as `<upload_id>.pdf` through a temporary name and a
   rename, then `ingest.store_upload` marks the upload `stored` and creates its one job in the
   same transaction, then the quarantine copy is deleted. A crash between any two of these
   steps is repaired by the next pass: the copy is repeated (same name, same bytes), a row
   that is already `stored` only has its quarantine file removed.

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
  upload has waited 24 hours it becomes `rejected`, `try_again_later`, and its file is
  deleted; administrators see the count.
- Admission: when the oldest waiting file is older than 30 minutes, new uploads get `429`,
  `upload_limit` (the quarantine would only fill up).
- Two alarms for the monitoring of the deployment plan (section 11): clamd not answering for
  10 minutes; signatures older than 3 days. Both are numbers, no file names.

### 3.5 Development and tests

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
  through the same mover step. F-140 stays open for that half until then.
- Files already in the store. A one-time scan of the store before real data is a separate,
  small task (the mover's scan function over a list).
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

### 4.2 Proposal

- **Stop accepting uploads when less than 15 GB is free** on the file system that holds the
  quarantine. Answer `429`, `upload_limit`, `Retry-After: 3600`, nothing stored; the body does
  not say which limit it was, as the contract requires. Audited with its own internal reason
  (`disk_space`), so an administrator can tell the limits apart.
- **At most 30 uploads not finished** (received, or job queued or running), the admission cap
  the plan already asks for. The two numbers go together: 30 unfinished × 420 MB + 2 GB of
  quarantine is under 15 GB, so what was already accepted can always be finished, even in the
  worst case, after admission stops.
- **Warn at 25 GB free**: a number for the monitoring of section 11, beside the 80 % alarm
  that exists in the plan. At 100 GB the 80 % alarm fires at 20 GB free, between the two.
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
| `app.uploads` | As in the plan's "Schema": ID, uploader, suggested city, kind, target, SHA-256, size, status (`received`, `stored`, `rejected`), job, reason code, showroom suggestion, document, time. `ENABLE` and `FORCE` row level security. Read: own rows; holders of `contract:read_details` all rows. No insert, update or delete for `lease_app`. An index for every foreign key and for `(uploaded_by, created_at)` |
| `ingestion_jobs.kind` | The check gains `upload` (gap 2 of the plan). The old check is replaced by a wider one: additive in effect, but it is a constraint change, so the file may need the `.destructive.sql` name by the repository's rule. To be confirmed with the migration test before writing it |
| `ingest.submit_upload(...)` | Called by the API as the user. Checks `contract:upload`, the city or the target by the rules of OPEN-31, the daily limit (30), the quarantine cap, the unfinished cap. Same `404` for every target or city that is unknown, unreadable, outside the uploader's cities, unconfirmed or archived. Writes the upload row and the audit row. Returns the upload ID, or the earlier upload for the caller's own duplicate |
| `ingest.store_upload(id)`, `ingest.reject_upload(id, reason)` | Called by the mover only. The first marks `stored` and creates the one job through the existing internal enqueue path; the second marks `rejected` with a code of the closed list. Both refuse an upload that is not `received` |
| `authz.list_uploads(...)`, `authz.get_upload(id)` | The uploader's five states and the reason code, derived from the upload row, its job and its contract; own uploads only; an upload of someone else, an unknown ID and a malformed ID are the same `404` |
| Renewed contracts, once per statement | Decided by the Architect, 2026-12-27: one set-returning `authz` function that gives the renewed contracts among those the caller can read, with the access rule of `authz.is_renewed`. Used by the admin table, the reader list and every list that calls `authz.is_renewed` per row. A test that both functions agree for every kind of user; the table measured again, target p95 under 500 ms |

No new permission. Whether a new database login is needed is question 2.

The reason code for a page picture that is too large (the internal class
`a1_page_image_too_large`) is added to the closed list of the contract as
**`page_image_too_large`**: the document needs a new scan at a lower resolution or a smaller
page size; uploading the same file again does not help.

## 6. Differences from the plan, and questions

1. **When the job is created.** The plan says the request creates the job (`202` with one job
   queued), and also that an upload is `queued` while there is "no job yet (file still in
   quarantine, scan or move pending)". A job that exists before its file is in the store
   would be claimed by the loader and fail. **Proposed:** the request creates the upload row
   only; the mover creates the job when the clean file is in the store. The uploader sees
   `queued` in both steps, so the contract does not change. The mover finds its work by
   reading the quarantine directory, so `app.uploads` is still not a queue.
2. **The mover's database login.** It needs exactly two functions. Either it uses the
   existing `lease_fetch` (the login that today brings a file into the store and enqueues it;
   no new secret, but the sync and the upload path then share a login), or a new login
   `lease_mover` with only those two functions (one more secret, cleaner separation).
   **Proposed:** a new login; the two paths fail and are rotated independently.
3. **clamd's memory** on the 16 GB machine, after it is measured: accept it, or move the scan
   to a second small machine. Not answerable before the measurement.
4. **The route out for signature updates:** a second gateway like the model gateway, or the
   host downloads the files (it already may reach 443 for its own updates, section 6.4) and
   the containers only read them. **Proposed:** the host does it, so no container but the
   model gateway has a route out; the price is one more host tool, to be named.
5. **The thresholds** of section 4.2 (15 GB stop, 25 GB warning, 30 unfinished) and of
   section 3.4 (7 days, 24 hours, 30 minutes): proposed values, to be confirmed.
6. **`python-multipart`** (section 2): approve by name, or change the contract.
7. **The 4 in flight and 60 seconds** of section 2 are new limits that the contract does not
   name. They answer with the existing `upload_limit`, so no new code is needed.

## 7. Order of work, once approved

1. Migration 0037 with its database tests (every refusal, RLS of `app.uploads`, the same
   `404` body, read_all without upload rights, mass assignment on the form values), and the
   renewed-contracts function with its measurement.
2. The API route with the streaming reader, the limits and the three read routes.
3. The mover with the fake scanner; then the clamd container, its digest, the EICAR test.
4. The end-to-end test on the compose stack with a synthetic PDF.
5. The load test of the plan stays a separate step before real data.

Not in this pull request: the frontend screens; the folder-sync scan; the one-time scan of the
store; any change to the deployment package.
