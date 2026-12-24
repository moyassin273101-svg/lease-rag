# Page images for the confirmation screen — design

Status: **approved by the Architect (2026-12-24)** with the decisions of OPEN-30 below;
**nothing here is built**. Build order: the measurement (§9 step 1) now; the rest as migration
0035 after P-22 merges. Closes F-141 (High, blocks real data).

Decisions (OPEN-30, 2026-12-24); where a decision changes the text below, the decision wins:

1. The image bytes are stored in PostgreSQL under RLS (variant A of §3). If the measured
   estimate for 1,000 contracts exceeds 20 GB, the question goes back to the Architect.
2. 150 dpi, 8-bit grayscale PNG; final after the measurement. Grayscale is enough.
3. No first confirmation and no correction of terms while the contract's current document has
   no page images: `409`.
Synthetic data only; local development only.

## Problem (F-141)

OPEN-26 decision 3 says the confirmation screen "shows the PDF page beside the values". What the
API serves today for a contract's terms (`GET /api/admin/contracts/{id}/terms`, P-21) is the
extracted value, its page number and its confidence. No endpoint serves a picture of the page;
the page-text endpoint of `frontend-api-needs.md` §6 is not built either (F-125). Whatever the
screen shows beside a value therefore comes from the same extraction as the value. For a scanned
contract that is the OCR output compared with itself: an OCR error (a misread digit in a rent or
a date) is confirmed as fact. The confirmation of F-139 has no independent source until the
administrator can see the page itself.

## Decisions taken as fixed

- The image is produced in the Stage A sandbox. The API process never parses or renders a PDF
  and never decodes an image (ADR-0004).
- Every page gets an image, text-layer pages too: a wrong text layer is as possible as a wrong
  OCR reading, and the administrator must not need to know which kind a page is.
- One endpoint by contract ID and page number, with the authorization of the contract itself.
- The image has the lineage, retention and deletion of the document page it shows (rule 8).

## 1. Where the image is made

Today (`ingestion/steps.py`, A1): a page that needs OCR is rendered with pypdfium2 at 300 dpi,
8-bit grayscale, and written as `page-NNN.png` into the job's scratch directory by a
standard-library PNG writer (no image library in the sandbox). A2 reads these files. A
text-layer page is not rendered at all. The scratch directory is deleted after every job.

Change:

1. A1 renders **every** page a second time at the display resolution and writes
   `view-NNN.png` beside the OCR image. Same library, same writer, same sandbox
   (`network_mode: none`, read-only root, no database variable). The 300 dpi OCR image is not
   reused: making it smaller needs an image library, and rendering twice does not.
2. `A1Page` gets `view: ViewName` (pattern `^view-[0-9]{3}\.png$`), required for every page.
3. Stage B (the loader) accepts a job only when every page has its view file. A missing or
   refused file fails the job as `integrity_mismatch`, like the page-count cross-check: a
   contract is never loaded with pages that cannot be shown.
4. Before storing, the loader checks each file **without decoding it**: a regular file (not a
   link) directly inside this attempt's scratch directory; size under the cap; PNG signature;
   `IHDR` first with 8-bit grayscale and width and height inside the bounds for the page size
   limit; only `IHDR`, `IDAT`, `IEND` chunks; chunk lengths that add up to the file size. The
   loader never inflates the pixel data.

Residual risk, stated and not removed: a PDF that takes over the pdfium process could write a
PNG built to attack the image decoder of the administrator's browser. The checks in step 4
narrow this (no ancillary chunks, bounded dimensions) but do not decode. The response headers
of §4 and the browser's own sandbox are the remaining controls.

## 2. Resolution and format

Proposal, **to be measured before it is fixed** (OPEN-30):

| Choice | Proposal | Why |
|---|---|---|
| Format | PNG, 8-bit grayscale | The writer exists and needs no dependency. JPEG or WebP need an image library in the sandbox (a new dependency, approved by name) |
| Resolution | 150 dpi (A4: 1240 × 1754 px) | Digits and Arabic diacritics of a 10 pt line stay readable with one zoom step. 300 dpi quadruples the pixels |
| Colour | none | A stamp or a signature is still visible in gray. Colour triples the raw data |
| Cap | 4 MB per page image, refused above | Bounds a response and a row |

Not measured: no size or time figure exists yet. A scanned page compresses badly as PNG (scan
noise); an estimate of 0.3–1.5 MB per scanned page at 150 dpi is a guess from the format, not a
result. The measurement (first step of the build, synthetic scans only): bytes per page and
render time per page at 100, 150 and 200 dpi, for the synthetic text-layer and scanned sets;
then the legibility of rent digits and dates at each, judged on the screen.

## 3. Storage

Size for 1,000 contracts is pages × bytes per page. Neither is known: the page limit is 100 per
document, the real average is unknown (the real contracts are not read, OPEN-7), and bytes per
page come from the measurement above. With 10 pages on average and 0.5 MB per page the total is
about 5 GB; with 1.5 MB, 15 GB. Old versions of a document add to it.

Two places can hold the bytes. Both keep one row per page image in a new table
`app.page_images (document_id, page_number, contract_id, city_id, archived, sha256, byte_size,
width, height, created_at)`, with the foreign keys of `app.contract_pages` (document, and
contract with `city_id` and `archived`, `ON UPDATE CASCADE`), `ENABLE` and `FORCE` row level
security, the same select policy as `app.contract_pages`, insert for the loader only inside its
running job, and an index on every foreign key (rule 13).

| | A — bytes in PostgreSQL (`bytea` column on that row) | B — files in a page-image volume, row holds the hash |
|---|---|---|
| Access control | RLS decides on the bytes themselves | RLS decides on the row; the API then opens a file |
| Path handling | none exists | The path is built from `document_id` and `page_number` of the row, never from the request; opened under a fixed root, no links followed |
| API container | no new mount | a new read-only mount of the image volume (the API has no file store today) |
| Loader | inserts in the same transaction as the pages | needs write access to a volume (it has the PDF store read-only today); file and row can disagree after a crash, so a sweep is needed |
| Move to another city, archive | the cascade of the foreign key | the cascade for the row; the file does not move |
| Deletion | with the page row | row, then file; a second step that can fail |
| Backups | images are in every database backup and in WAL | a separate backup of the volume, or none: images can be rendered again from the stored PDF |
| Cost | database grows by the full size (5–15 GB in the examples above); dumps and restores slow down | database stays small |

Recommendation: **A while the measured total stays under about 20 GB**, because access,
lineage and deletion are then one mechanism that already exists and is tested, and the API
gets no file access. Above that, B. This is an Architect decision (OPEN-30).

Either way the image is stored per document page, not per extraction run: a reprocessing of
the same PDF renders the same picture. A reprocessing writes the image only when none is stored
or the hash differs (changed render settings).

## 4. Endpoint

`GET /api/contracts/{contract_id}/pages/{page_number}/image` — permission `contract:read`.

- Identity from the server-side session only. `contract_id` is a UUID, `page_number` an integer
  from 1 to 100; anything else is `404`.
- One parameterized statement in the user's transaction, under RLS: the image of that page of
  the contract's **current** document. No row for any reason (unknown contract, a city the
  user cannot read, archived, page outside the document, image not stored yet) is the same
  `404` with the same body. No other status tells the cases apart.
- A waiting contract (the unassigned city) is readable through this endpoint by exactly the
  users the existing rule lets read it (`authz._can_read_contract`, migration 0015): holders
  of `contract:read_all` and administrators with `contract:assign_city`. The new table's
  policy is the one of `app.contract_pages`; the endpoint adds no rule of its own.
- No client-supplied path, file name, version or run. The response has no file name from the
  source.
- Headers: `Content-Type: image/png` (fixed, never derived from the bytes),
  `X-Content-Type-Options: nosniff` and the security headers the middleware already sets,
  `Cache-Control: private, no-store` (the middleware sets `no-store`; `private` is added),
  `Content-Disposition: inline` without a name, `Content-Length` from the stored size.
- Audit: one `contract.read` row per served image, detail
  `{"operation": "page_image", "page": n}`, in the same transaction, as the other contract
  reads are audited (there is no page-text endpoint to copy from). A `404` is not audited as a
  read, as elsewhere.
- Logs: request ID, status and duration only; no bytes, no contract number.
- Limits: the existing per-user request limits apply. A page-image limit of its own is added
  only if the load test shows a need.

Frontend (frontend agent, after the API exists): fetched with the session cookie, shown from
an object URL that is revoked when the panel closes; nothing is written to storage or to a
cache; zoom and the page number of each reading from the terms endpoint. Until an image
exists the panel says so and never shows extracted text in its place.

## 5. Lineage, retention, deletion

- Lineage: `document_id`, `page_number`, `contract_id`, `city_id`, `archived` on the row, kept
  right by the same foreign keys as the page. A move to another city or an archive changes
  what the image's readers are in the same statement that changes the contract's.
- Versions: a new version of a document gets its own images. The endpoint serves the current
  document only. Images of earlier versions stay as long as their page rows stay.
- Retention: that of the document. Contracts are kept indefinitely and there is no deletion
  feature (OPEN-5, decided). If a hard deletion is ever built, the image goes with the page
  row (variant A: the same delete; variant B: row, then file, with a check that no file is
  left). As for every deleted row, backups keep it until they expire (OPEN-10).
- Scratch: unchanged. The view files are deleted with the job directory.
- Embeddings, chunks and fields do not change.

## 6. Backfill

Documents ingested before this change have no images. The original PDF of each is in the
store, so nothing is lost.

- A `reprocess` job (the kind exists) for every current document without images, queued by an
  administrator command in batches, oldest first, behind new work. No second queue (ADR-0010).
- A reprocessing may read a value differently from the confirmed one; OPEN-26 decision 4
  already covers this (the confirmed value stays, the contract is flagged).
- The development database is not touched by this; the dev stack gets its images when the
  project lead reloads it.
- Proposed rule (OPEN-30): a contract whose current document has no images cannot be
  confirmed, and its terms cannot be corrected (`409`). Otherwise the backfill period is a
  window in which F-141 still applies.

## 7. Tests

Database and API, synthetic PDFs only:

- Cross-city: a reader of city A gets `404` for a page image of a contract in city B, with the
  same body as for an unknown contract; a holder of `contract:read_all` gets the image.
- Page out of range: 0, page count + 1, 101, a non-number: `404`.
- Waiting contract: the administrator gets the image; a city reader gets `404` (and an
  uploader, once P-23 adds that role).
- Archived contract: `404` for everyone who gets `404` for the contract.
- Moved contract: after a move from A to B the reader of A gets `404`, the reader of B the
  image.
- Deletion: when the page row is deleted (as the owner, in the test only) no image remains;
  variant B also checks the file.
- No permission (`contract:read` missing) and no session: the answers of the other contract
  endpoints.
- Headers: content type, `nosniff`, `Cache-Control: private, no-store`.
- Audit: one `contract.read` row with the page; none for a `404`.
- Loader: a job with a missing view file, a file over the cap, a link, a file with an extra
  chunk or wrong dimensions loads nothing (`integrity_mismatch`); the loader as `lease_ingest`
  cannot insert an image for a contract outside its running job.
- Sandbox: T16 still holds for A1 (no network, no database variable); every page of a mixed
  synthetic PDF gets a view file.
- Catalog: snapshot, RLS `ENABLE` and `FORCE` on the new table, indexes on its foreign keys.
- Unit: the access declaration of the new route.

## 8. Gaps against the code on `main` (read 2026-12-24)

| # | Today | Needed |
|---|---|---|
| 1 | A1 renders only pages that need OCR | render every page for viewing |
| 2 | `A1Page` has `image` (OCR) only | `view` field and pattern |
| 3 | A1 time limit 300 s; scratch sized for OCR images | measure with 100-page documents; raise the limit only from a measurement |
| 4 | The loader stores text only | file checks and the insert (A) or the copy and the sweep (B) |
| 5 | `lease_ingest_rw` has no grant for images | insert inside the running job only, by policy |
| 6 | No page endpoint of any kind (F-125) | the image endpoint; the text endpoint stays a separate decision |
| 7 | Middleware sets `no-store` | `private, no-store` on this route |
| 8 | Dev seed contracts have no documents | the screen needs ingested synthetic PDFs to show anything |
| 9 | #69 (frontend terms screen) has no image panel | frontend work after the API |

## 9. Order of work (after approval)

1. Measurement in the sandbox with synthetic PDFs; report; OPEN-30 decided.
2. One additive migration (the table, grants, policies, indexes), A1 and loader changes, tests.
3. The endpoint, its tests, `frontend-api-needs.md`.
4. Backfill command; the confirmation rule of §6 if approved.
5. Frontend panel (frontend agent).
