# Bulk import, duplicates, expired contracts and chat on current contracts — design for review

Status: **design for the Architect's review, 2026-12-31. Nothing here is built.** No code, no
migration. Synthetic data only; real contracts stay out until OPEN-7, and no upload of a real
contract before the real virus scan has passed (F-140).

Builds on [p23-uploads-design.md](p23-uploads-design.md), migration 0037,
[ADR-0006](../adr/0006-contract-lifecycle-renewals.md),
[ADR-0008](../adr/0008-city-based-access.md) and [deployment-plan.md](deployment-plan.md)
section 12.

Marks: **[M]** measured for this document (section 9 says how). **[C]** read in the code on
`main` at `cfcb562`. **[E]** arithmetic from measured numbers. **[U]** not checked.

## 1. Summary

1. The import uses the one existing path (quarantine, scan, store, queue). A batch adds a record,
   its own limits, a lower job priority and a pause. No ZIP, no second path.
2. **One lane is enough for 1,000 contracts**: about 14 hours for 10 pages each and 37 hours for
   30 pages, on this workstation [E]. Pages that read as slowly as those of the spike would take
   about 25 and 70 hours [E].
3. **3,000 contracts of 30 pages do not fit the 100 GB disk.** The import pauses at about 2,200 [E].
4. The duplicate rule in the order (same tenant, unit and start date) cannot work on scans: it
   found 10 of 36 copies. A rule on the number, or the start date with one more agreeing value,
   found 35 of 36, with no false pair [M].
5. The chat gap is confirmed [M]. Its fix needs no migration and ships first, on its own.
6. Three things must change or a long import fails by itself (section 2, rows 5 to 7).

## 2. Where the code differs from the order

| # | The order, or what one would assume | What the code does [C] | Consequence here |
|---|---|---|---|
| 1 | The suggested city of a batch is optional | `app.uploads.city_id` is `NOT NULL`, and `authz.submit_upload` refuses a `new` upload without a city | A batch without a city stores the reserved `UNASSIGNED` city; the API shows `city: null` |
| 2 | A reason per file | No file name is stored (0037: "No file name, no path"), and a file refused while its body is read leaves no row | A manifest row per file, by hash (3.2). The browser shows the names again from its own folder |
| 3 | Limits of 30 a day, 30 unfinished, 2 GiB | Also: 2 uploads at once a user and 4 in total; no upload while the oldest file has waited 30 minutes for its scan; 120 API requests a minute. The 30 unfinished count everybody's files, not one user's | Each needs a rule for a batch (3.3) |
| 4 | Normal uploads do not wait behind a batch | `ingest.claim_job` takes `available_at, created_at`; there is no priority. The mover takes the oldest file first | A priority on the job, and in the mover's list (3.4) |
| 5 | Processing pauses when the disk is low | **The loader never looks at the free space.** A full disk is `load_failed`, tried three times within minutes, then `dead` | The loader checks before it claims a job (3.5) |
| 6 | A pause is not a failure | The mover waits below the threshold, but **after 24 hours it rejects the waiting files as `upload_again`** (`disk_space` is not in `_HOLD`) | `disk_space` becomes a hold: nothing is rejected (3.5) |
| 7 | One bad file never stops the batch | True for files. A service that is down is different: with the embedder stopped, every job does its OCR, fails, and is `dead` after three attempts | The loader pauses while the embedder does not answer (3.5) |
| 8 | "Archive" is a status | ADR-0006 lists `archived` as a status. In the code it is a separate flag that hides the contract; the derived status is `active`, `expired` or `renewed` | The view never uses the flag (5.1) |
| 9 | Contracts that read as active | **A contract whose end date was not read is `active`.** 13 of 96 synthetic scans lost their end date [M] | "End date unknown" is shown and filtered on its own (5.1, 7) |
| 10 | Chat: only `search_passages` lacks a status | The same query serves `POST /api/search` and the chat path without tools; `Source` has no status, so no citation can show one | All three change together (6) |
| 11 | When only old contracts match, say so | Vector search always returns the nearest passages, so "no active passage" practically never happens | A rule on words found only in old contracts (6.3) |
| 12 | Decide "new version" for a waiting file | A document cannot move to another contract (p23 design, 6.4): today the file is rejected and uploaded again by hand | The server files it again from the store (4.4) |

## 3. Bulk import (A)

### 3.1 Flow

1. The administrator picks files or a folder. The browser hashes every file (SHA-256; it needs
   HTTPS or `localhost`) and sends the list of hashes and sizes, 200 at a time.
2. The server answers for each file: send it, or skip it with a reason.
3. The browser sends the files to the existing `POST /api/uploads`, with the batch's ID, at most
   2 at once. From there on nothing is new: quarantine, scan, store, one job.
4. After the last file is accepted the browser may close. The import page shows the progress from
   the server at any time.

**Resume:** pick the same folder again. The same hashes are answered with "skip", and only what
is missing is sent. The path and the folder's name never leave the browser. The file name goes
with the upload as today, for the showroom suggestion only. The city never comes from either.

### 3.2 The batch record

`app.import_batches`: owner, suggested city (or none), number of files announced, state (`open`,
`closed`), times. `app.import_files`: one row a file, key `(batch_id, content_sha256)`, with the
size, the upload (once accepted) and a reason code (when it was skipped or refused).

RLS as for `app.uploads`: `ENABLE`, `FORCE`, **no grant for `lease_app`**; only definer functions
read and write them, and they answer for the owner's own batches. Another administrator gets
`404`. The contracts of a batch are in the ordinary confirmation queue for every administrator.

The state of a file is derived, never stored twice:

| State | Meaning |
|---|---|
| `not_sent` | Announced, not received yet |
| `already_in` | "Already in the system": a live document or a waiting upload has these bytes. Counted, not an error |
| `queued`, `processing`, `awaiting_confirmation`, `confirmed` | As for a normal upload |
| `failed` | With a code of the existing closed list. `can_retry` is true for `try_again_later` |
| `skipped` | The caller's own earlier upload of the same bytes was rejected by an administrator, or failed for the file itself in the last 7 days (the rule of p23 design 2.4). Sent only when the administrator asks for it |

- A hash the browser declares is a hint for skipping. `authz.submit_upload` compares the hash the
  API computed with the manifest; a file that was not announced is refused.
- **One open batch in the whole system.** A batch closes by itself 24 hours after its last file,
  or by its owner. Closing stops new files; files already accepted go on.
- At most 3,000 files a batch.

### 3.3 Limits

A normal upload keeps every limit it has. Files of a batch are left out of the normal counts, so a
batch cannot use up anybody's 30, and have their own:

| Limit | Normal upload (unchanged) | File of a batch |
|---|---|---|
| Who | `contract:upload` | `contract:import` (new, in the `administrator` role) and `contract:upload` |
| A day | 30 | None; the batch's 3,000 files and one open batch are the bound |
| Unfinished | 30, everybody's normal uploads together | None. That limit keeps room on the disk for accepted work; for a batch the pause of 3.5 does this |
| Quarantine | 2 GiB in total | 1 GiB of these 2, so 1 GiB is always left for normal uploads |
| At once | 2 a user, 4 in total | 2 slots of its own |
| Scan backlog, 30 minutes | Looks at normal files only | Looks at the batch's files only |
| Free disk | Refused under 20 GB | Refused under 25 GB |
| File size, pages, time | 20 MB, 100 pages, 60 s | The same |

A refusal is `429` with `Retry-After`, as today; the browser waits and goes on.

**The 20 MB limit will be met.** 30 dense pages scanned at 300 dpi are 16.8 MB [M], so a scan of
that kind passes 20 MB at about 36 pages [E]. Such files are listed as `too_large`. Whether the
limit rises is a decision for later, with the real sizes.

### 3.4 Priority

`app.ingestion_jobs.priority`: 0 for normal work, 10 for a batch and for the page-picture
backfill. `claim_job` orders by `priority, available_at, created_at`; the queue index follows. The
mover handles normal files first and at most 10 batch files a pass, then looks again.

A running job is not interrupted. A normal upload waits for at most the one job in hand: 45
seconds for 10 dense pages [M], about 2 minutes for 30 [E]. Normal work cannot starve a batch: it
is limited to 30 a user a day.

### 3.5 Pause, not fail

Before the loader claims a job it checks, and it claims nothing while a check fails:

- **Free disk**: 20 GB for normal jobs (the existing setting), 25 GB for batch jobs. The batch
  stops first and the last 5 GB stay for daily work.
- **The embedder answers** its health check.

A paused queue changes no job and uses no attempt. It goes on by itself. The loader's log line
names `blocked=` as the mover's does, for the monitoring alarm; the batch page shows
`paused: disk_space` or `paused: processing_unavailable`. In the mover, `disk_space` joins `_HOLD`.

One job that is running when the threshold is reached can still write about 420 MB, plus about 1 GB
of scratch: far below 20 GB. The condition of p23 design 4.3 stays: one file system for all.

### 3.6 Disk arithmetic

Room for an import: 100 GB, less 15 for system and images, less the 25 GB pause = **60 GB**, on
an empty database [E].

| A file | Original | Page pictures | Text and vectors | Total |
|---|---|---|---|---|
| 10 dense scanned pages [M] | 5.5 MB | 3.3 MB | 0.2 MB | 9 MB |
| 30 dense scanned pages [M] | 16.8 MB | 10.1 MB | 0.5 MB [E] | 27 MB |
| The worst the limits allow | 20 MB | 400 MB (100 pages × 4 MB) | about 2 MB | 422 MB |

| Import [E] | 10 pages | 30 pages | Worst case |
|---|---|---|---|
| 1,000 files | 9 GB | 27 GB | 422 GB: pauses after about 140 files |
| 3,000 files | 27 GB | 82 GB: **pauses after about 2,200** | 1,266 GB: pauses after about 140 files |

- Add up to 1 GiB of quarantine and 1 GB of scratch while it runs.
- The worst case cannot be reserved on any disk we plan; the pause is what makes it safe.
- 3,000 × 30 pages is also 30 GB of pictures, over the 20 GB at which OPEN-30 asks to decide again
  where they are stored.
- Very noisy pages were 1.5 MB each in an earlier test (page-images-plan.md): then 30 pages are
  about 62 MB a contract, and 1,000 contracts just pass the 60 GB. **Look at the real average after
  the first 20 files.**

### 3.7 Time

| Step, one job, one CPU a service [M] | 10 dense pages | 30 dense pages |
|---|---|---|
| A0 and A1 (check, render) | 5 s | 11 s |
| A2 (OCR) | 24–27 s | 74 s |
| Vectors | 14 s (19 passages) | about 41 s [E] |
| Whole job, loading included | **45 s** | about 127 s [E] |

Memory: the largest step used 145 MB, its container 188 MB, of a 1 GB limit [M].

With 5 seconds a job added for the services' polling (assumed), one lane, day and night [E]:

| | 10 pages | 30 pages |
|---|---|---|
| 1,000 contracts | 14 hours | 37 hours |
| 3,000 contracts | 42 hours | 4.6 days |
| 1,000, if OCR takes the 6.4 s a page of the spike | 25 hours | 70 hours |
| 3,000, the same | 3 days | 8.7 days |

- **Proposal: one lane.** Only the last case passes the week named in deployment-plan.md section
  12, and it does not fit the disk either. More lanes also need separate scratch volumes (F-80).
- The cheaper step, if time matters, is the embedder: a third of the job at one CPU.
- These are this workstation's numbers. The server's CPU was not measured [U]: the first 20
  synthetic scans there give the real number, and the batch page shows the measured rate.

### 3.8 Statistics without a manual step (F-142)

`maint.refresh_statistics()`: a definer function that runs `ANALYZE` on the tables ingestion
writes. The existing worker calls it at its five-minute turn; the function does the work only when
100 documents were loaded since the last time, or when the queue has become empty and something
was loaded. The definer role gets the `MAINTAIN` privilege on exactly these tables; the login gets
`EXECUTE` and still reads no table.

Checked [M]: the maintenance login refreshed the statistics of a table with forced RLS this way.
`MAINTAIN` also allows `VACUUM`, `REINDEX`, `CLUSTER` and `LOCK TABLE`, not reading. This is a new
privilege **for the security review**.

### 3.9 Failed files

The list can be filtered by `failed`. "Run again" queues a new job from the stored file for
`try_again_later`, for one file or all of them. `upload_again` files are answered "send" when the
folder is picked again. Everything else needs another file, and the reason says which.

## 4. Duplicates (B)

### 4.1 The same bytes

As today: one live document a content, enforced by the unique index. In a batch it is counted as
`already_in`, before the file is sent.

### 4.2 What the extraction gives today

48 synthetic contracts, each as a text PDF and as two scans (plain, and rough "handwritten
style"): 96 scans [M].

| Field | Text layer, right | Scan: right | Scan: missing | Scan: **wrong** |
|---|---|---|---|---|
| Contract number | 48 of 48 | 93 | 3 | **0** |
| Annual rent | 48 | 91 | 5 | **0** |
| End date | 48 | 83 | 13 | **0** |
| Start date | 48 | 82 | 14 | **0** |
| Start date, Hijri | 38 | 66 | 30 | **0** |
| Lessor | 48 | 76 | 0 | 20 |
| Tenant | 48 | 67 | 0 | 29 |
| Unit | 48 | 32 | 9 | **55** |
| Previous contract number (12 contracts) | 12 of 12 | 8 of 24 | 16 | 0 |

Numbers and dates are right or missing. Names are often off by a letter. The unit is wrong more
often than right. Real contracts will be worse and use other labels; this says which fields can
carry a rule, not how good they are on real scans.

### 4.3 The rule

36 of these contracts, each as two different files, so 36 true pairs a column; and all 630 pairs
of different contracts, renewals included [M]:

| Rule | Text and scan | Scan and rough scan | False pairs |
|---|---|---|---|
| Same tenant, unit and start date, exactly (the order) | 10 of 36 | 7 of 36 | 0 |
| Same contract number | 33 | 33 | 0 |
| **Same number, or same start date with one of: a common word of the tenant's name, the rent, the end date** | **35** | **35** | 0 |

Proposed: the last one, compared after the folding the search uses. Confirmed values are used
where a person confirmed them, readings otherwise. The unit is shown and never decides.

A second flag, **possible renewal**: the start date is the day after the other contract's end
date, with a common word of the tenant's name; or the previous contract number names it. Not
measured.

Limit: many tenants starting on the same day at the same rent (a new building) would give false
flags. A flag only costs a look.

### 4.4 Flag and decision

- `ingest.flag_duplicates(job)`: a definer function the loader calls in the transaction that loads
  the document, for its running job only. It writes pairs to `app.duplicate_flags` and returns a
  number. The loader still reads no other contract. The confirmation of a number or of terms runs
  the same comparison again.
- The administrator (`contract:assign_city`) sees both side by side: readings, confirmed values
  and page pictures. When the other contract is not readable to them, the flag says only that such
  a contract exists, as `number_conflict` does today.
- **A waiting contract with an open flag cannot be confirmed** (`409`, `duplicate_open`) until a
  person decides:

| Decision | What happens |
|---|---|
| Duplicate | The waiting upload is rejected with the new reason `duplicate`; nothing is deleted. When both are already confirmed, one of them is hidden with `authz.archive_contract`, a separate decision of a holder of `contract:archive`. **That function has no API route and no screen today** [C]; pull request 3 adds the route |
| New version | The waiting upload is rejected and **filed again by the server** as a version of the other contract, from the stored file: no second upload, no second scan. It then waits in the version queue as today |
| Renewal | The confirmation opens with the renewal link filled in; the person confirms |
| A different contract | The pair is recorded as different and is not shown again |

Nothing is merged, linked or dropped without this. Every decision is audited with both IDs.

## 5. Expired contracts (C)

### 5.1 The two views

Status stays derived. `authz.archive_contract` is not used, nothing is deleted, and history
questions keep working.

| View | Contents |
|---|---|
| **Current** (opens first) | `active` |
| **Archive** (tab: «الأرشيف») | `expired` and `renewed` |

`GET /api/contracts` has no status filter today; it gets `view`. The filter is in SQL, under RLS,
before the `LIMIT`. A search by number that finds nothing in the open view says whether the other
view has it. The admin table keeps its status filter and gets the same tabs.

A contract without a readable end date stays in "Current" with the mark "end date unknown" and has
its own filter, so that a person fills it in.

The tab is a different thing from the archive flag, which the contract page and the admin table
already show under the word «الأرشفة» for a hidden contract. I propose «عقد مخفي» there, so that
«الأرشيف» means only this tab.

### 5.2 Expired without a renewal: a work item

`expired` already means "end date passed and no confirmed renewal". The list for the rent
department is `expired`, with a confirmed number, and no follow-up recorded. It has its own filter,
its own count on the start page, and the oldest end date first. An upload of kind `renewal` that
waits for its decision is shown on the row.

`app.lease_followups`, append-only, by a holder of `contract:confirm_terms`: `left`,
`renewal_in_progress`, `continues` (with a date), and who and when. A follow-up takes the contract
off the list; `renewal_in_progress` brings it back after 60 days (a proposed number).

### 5.3 Automatic renewal clauses

- **Suggestion:** a rule on the folded text looks for the clause wording («يتجدد تلقائيا», «يجدد
  تلقائيا», «تجديد تلقائي», «ما لم يخطر أحد الطرفين الآخر») and for its opposite («لا يتجدد»,
  «باتفاق مكتوب», «بموافقة الطرفين»). It is stored as a field reading, `auto_renewal`, with page
  and place, so the screen shows the clause beside the page picture. Both kinds of wording in one
  contract give "unclear".
- **Answer of a person**, with the terms: `automatic`, `by_agreement` or `not_stated`, the notice
  period when stated, who and when. Until then the contract reads "renewal clause: not checked".
- On the work list, contracts that may renew automatically come first and are marked.
- The synthetic contracts have renewal clauses by agreement only; the tests need new variants with
  an automatic one. No accuracy is claimed before that is measured.
- **The status does not change** because of a clause. What a confirmed automatic renewal means is
  **OPEN-34**, for the lead.

## 6. Chat on current contracts (D)

### 6.1 The gap, confirmed

- The tool refuses a `status` argument, and nothing in what it returns names a status [M].
- Synthetic pair: SYN-0001 was renewed by SYN-0002. One question returns the passages of **both**,
  with nothing to tell them apart. `list_contracts` gives SYN-0002 only [M].
- 1,000 synthetic contracts, 60 % active: of 96 passages given to the model for 24 questions,
  **37 were of expired or renewed contracts** (a user who reads everything) [M].

### 6.2 The change

- `search_passages` gets `status`: `active` (default), `expired`, `renewed`, `any`, as the other
  tools. The rules for the model say: history questions pass a status or `any`.
- **A contract named by its number is found whatever its status.** The server decides this, not
  the model: a word of the user's message or of the query that equals the number of a readable
  contract, after folding, adds that contract to the search.
- Every source carries the status: in the text the model reads, in the `citations` event, and on
  the screen beside the number, also in stored conversations (read at reopening, not stored).
- The filter is one list of allowed contracts, computed once a statement under RLS, used by both
  halves of the search before their `LIMIT`. The status has one definition in the code.
- `POST /api/search` and the chat path without tools use the same query. Proposed: the chat
  without tools defaults to active as well; the search screen shows the status, gets a filter,
  and opens on active.

Cost, 30,000 passages, as `lease_app` under RLS, median (95th percentile) in ms [M]:

| | Keyword, today | Keyword, filtered | Vector, today | Vector, filtered |
|---|---|---|---|---|
| Reads everything | 144 (188) | 124 (173) | 8 (27) | 48 (76) |
| Two cities | 52 (69) | 50 (62) | 15 (16) | 20 (28) |

All 50 candidates came back each time, all active. The filtered vector search did not use the
HNSW index at this size; it is measured again at 50,000 and 150,000 passages before the merge. The
targets of F-108 stand (300 ms, 800 ms).

### 6.3 When only old contracts match

An empty result is not a usable sign (section 2, row 11). Rule: **a search word that occurs in old
contracts and in no active one**, counted over what the user may read. The tool then adds up to 2
passages of old contracts, under a line saying that they are from expired or renewed contracts,
and the model is told to say so. Example [M]: the number words of two expired contracts occur in
0 active and 30 old passages each; ordinary words (صيانة, غرامة) occur in thousands of both.

A rare word that happens to be only in old contracts adds a labelled passage. That is harmless.

### 6.4 Evaluation questions to add

After question 45, so that no number moves:

1. A clause question where the renewed contract answers differently: only the current one.
2. The same about the previous contract («قبل التجديد»): the old one, called renewed.
3. An expired contract by its number: found, called expired.
4. A tenant who has only an expired contract: answered, and said to be expired.
5. A question over "all contracts, old ones too": both, each with its status.
6. A contract number of another city, expired: the "no information" sentence, no hint.

## 7. Confirmation at this size (E)

No "confirm all"; every contract is confirmed by its own request.

- **Order:** read as active first (the nearest end date first), then unknown end date, then
  expired, the most recently ended first. Contracts with an open duplicate flag are a separate
  filter.
- **Screen:** readings on one side, the page picture on the other, opened at the page the selected
  value was read from. The next contract is loaded while this one is read.
- **Keyboard:** next and previous field, page forward and back, confirm and go to the next, skip.
  Confirm is never the key that only moves on, and a value that was not read stays empty until the
  person fills it or marks it "not stated". The keys are chosen with the frontend.
- City: the batch's city, else the reading's suggestion, is filled in and marked as a suggestion.
- Skipped contracts go to the end of this person's list; nothing is stored about it.

How long one contract takes a person is not known. Measure it on the first 20: at 1 minute each,
1,000 contracts are about 17 working hours.

## 8. Security, API, migrations, tests

### 8.1 Threats and controls

| Threat | Control |
|---|---|
| IDOR on batches and files | No table grant; functions check the owner; unknown, malformed and someone else's are one `404`. Tests with two administrators |
| The manifest used to ask "is this file in the system?" | `contract:import` only; the answer is what a duplicate upload already tells; it names no contract, city or user; 3,000 hashes a batch, one batch open; audited with counts |
| Disk exhaustion | 1 GiB of quarantine for a batch, the pause in the loader and the mover, the last 5 GB kept for normal work |
| Limits bypassed by calling a file "batch" | The database decides: permission, open batch of this owner, announced hash. A batch ID from anybody else is `404` and nothing is stored |
| One administrator blocks imports for all | A batch closes 24 hours after its last file |
| Audit volume | About 8 rows a file through ingestion and confirmation, and one a page picture viewed [E]: tens of thousands for 3,000 files. Manifest calls are one row each, with counts; a skipped file writes none |
| A wrong decision hides a contract | Nothing is deleted; every decision is audited and names a person; "different" can be opened again |
| A flag tells about a contract the user cannot read | It says only that one exists |
| Instructions in contract text («renewed automatically») changing a status | A reading never changes a status |
| File names carry personal data | Not stored, not logged, not in the audit |
| City from the client (ADR-0008, point 9) | The batch's city is a suggestion by a person, as OPEN-28 allows for an upload; it gives nobody access. A person confirms the city of every contract |

### 8.2 API for the frontend

All: session, trusted `Origin` on writes, unknown fields `422`, one `404`.

| Route | Permission | What |
|---|---|---|
| `POST /api/admin/imports` | `contract:import` | `{city_id: uuid or null, expected_files: 1–3000}` → `201` with the batch; `409`, `import_open` when one is open |
| `GET /api/admin/imports`, `GET /api/admin/imports/{id}` | the same | `{id, city, state, paused, expected_files, counts, files_per_hour, created_at, closed_at}`. `counts`: one number a state of 3.2. `paused`: `null`, `disk_space` or `processing_unavailable` |
| `POST /api/admin/imports/{id}/manifest` | the same | `{files: [{sha256, size}]}`, at most 200 → `[{sha256, action: "send" or "skip", code}]`. The same list again gives the same answer |
| `POST /api/uploads` (existing) | `contract:upload`, and `contract:import` with a batch | One more part, `batch_id`: only with `kind=new` and without `city_id` |
| `GET /api/admin/imports/{id}/files?state=&cursor=&limit=` | `contract:import` | `{sha256, size, state, reason_code, can_retry, showroom_suggested, contract_id}` |
| `POST /api/admin/imports/{id}/retry` | the same | `{files: [sha256]}` or `{all: true}` → `{queued}` |
| `POST /api/admin/imports/{id}/close` | the same | `204` |
| `GET /api/admin/duplicates?state=open`, `GET …/{id}` | `contract:assign_city` | The two sides, which values agree |
| `POST /api/admin/duplicates/{id}/decide` | the same | `{decision: "duplicate", "version", "renewal" or "different"}` → `204`; `409` when already decided |
| `POST /api/admin/contracts/{id}/archive` | `contract:archive` | 4.4: hides a confirmed duplicate; calls the existing function |
| `GET /api/admin/pending?order=review` | the same | Section 7; the item gains `read_status` (`active`, `expired`, `unknown`) and `duplicate_open` |
| `GET /api/contracts?view=current` or `archive` | `contract:read` | 5.1; without `view` as today |
| `GET /api/admin/followups`, `POST /api/admin/contracts/{id}/followup` | `contract:confirm_terms` | 5.2, with a `total` |
| `PUT /api/admin/contracts/{id}/renewal-clause` | `contract:confirm_terms` | 5.3 |
| `POST /api/chat`, `POST /api/search` | as today | Each source and result gains `status`; the search request gains `status` |

### 8.3 Migrations

Numbers are given when the pull request opens (0038 and 0039 are taken by open branches).

| Migration | Contents | Kind |
|---|---|---|
| Import | `contract:import` and its role row; `app.import_batches`, `app.import_files` with RLS and an index on every foreign key; `app.uploads.batch_id`; `ingestion_jobs.priority`; `authz._upload_limit`, `submit_upload`, `ingest.received_uploads`, `store_upload`, `claim_job`, `authz.request_page_image_backfill` restated; the queue index replaced; `maint.refresh_statistics` and `MAINTAIN` | Drops one index: `.destructive.sql`, for approval |
| Duplicates and follow-up | `app.duplicate_flags`, `app.lease_followups`, the renewal-clause columns; `ingest.flag_duplicates`, the decision functions, filing again from the store; the reason `duplicate` | Widens one check: `.destructive.sql`, for approval |

Chat (D) and the two views (5.1) need none.

### 8.4 Tests and acceptance

| Part | Accepted when |
|---|---|
| Chat | The case of 6.1 gives the active contract only; `any` gives both, each with its status; a number finds an expired contract; a foreign number finds nothing; no old passage takes a place under the `LIMIT`; F-108 targets at 50,000 passages; the old evaluation questions pass as before and those of 6.4 pass |
| Import | 200 synthetic files, 10 of them bad: 190 load, 10 have the right reason. The same folder again sends 0 files. The browser closed half-way: resumed without a double |
| Priority | A normal upload during a batch is the next job claimed |
| Pause | Below the threshold: no job claimed, none failed, no attempt used, also after 25 simulated hours; it goes on by itself. The same with the embedder stopped |
| Limits | A normal uploader's limits are unchanged while a batch runs; a batch ID of someone else, a closed batch, a hash not announced: refused, nothing stored |
| Access | Two administrators, an uploader, a reader and `read_all` on every new route; catalog tests for the new tables; T-numbers added to database-security.md section 15 |
| Statistics | After a load the statistics are new without a manual step; the maintenance login still reads no table |
| Duplicates | The 36 pairs of 4.3 stay a regression test: at least 33 found, no false pair; no decision happens without a person; each of the four outcomes |
| Views, follow-up | Counts of the two views add up to the readable contracts; history questions answer as before; a follow-up takes a contract off the list |
| Review | Order as in section 7; a contract with an open flag is refused; the keyboard path in the end-to-end test |

### 8.5 Three pull requests, in order

1. **Chat on current contracts** (D) and the two list views (5.1). No migration. The chat part
   does not depend on the views and can go alone.
2. **Bulk import** (A).
3. **Duplicates, expired contracts, fast review** (B, 5.2, 5.3, E).

The screens go to the frontend agent as usual, after the API of each part. The first large import
should wait for number 3: without it, a thousand contracts wait in an unsorted queue and possible
duplicates are not flagged.

## 9. How it was measured

2026-12-31, on the 16-core development workstation, in throwaway containers and databases, with
synthetic documents only. No provider was called.

- OCR: the real steps A0 to A2 in the ingest image, without network, 1 CPU and 1 GB; dense pages
  of about 28 full lines, alone and with four containers at once (2.8 to 3.2 s a page).
- Whole job: the real loader and the real embedder (1 CPU, 2 threads; development uses 4), two
  scans of 10 pages.
- Fields and rules: `lease_rag.dev.synthetic`, seed 77.
- Search: 1,000 generated contracts, 30 passages each, 60 % active, 25 % expired, 15 % renewed.
  The vectors were random, so the vector column measures cost and not quality.
- Not measured: the server's CPU, a real scan by ClamAV, a full batch, real contracts.

## 10. Decisions asked of the Architect

| # | Question | Proposal |
|---|---|---|
| 1 | The limits for a batch (3.3) and one open batch in the system | As written |
| 2 | `MAINTAIN` for the maintenance definer role (3.8) | Yes, on the named tables only |
| 3 | An open duplicate flag blocks the confirmation (4.4) | Yes |
| 4 | Filing a waiting file again as a version, from the store (4.4) | Yes |
| 5 | The search screen opens on active contracts (6.2) | Yes |
| 6 | «عقد مخفي» as the shown name of the archive flag (5.1) | Yes |
| 7 | 3,000 contracts of 30 pages do not fit 100 GB (3.6) | Decide after the real average of the first 20 |

For the project lead: **OPEN-34** (automatic renewal), in
[database-security.md](../security/database-security.md) section 16.
