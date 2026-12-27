# Page images for the confirmation screen — design

Status: **approved by the Architect (2026-12-24)** with the decisions of OPEN-30 below;
**built in migration 0035** (`feat/page-images`) except the frontend panel: see "As built" at
the end. F-141 (High, blocks real data) stays open until the panel shows the picture.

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

Written before the measurement below (kept for the record): no size or time figure existed. A scanned page compresses badly as PNG (scan
noise); an estimate of 0.3–1.5 MB per scanned page at 150 dpi is a guess from the format, not a
result. The measurement (first step of the build, synthetic scans only): bytes per page and
render time per page at 100, 150 and 200 dpi, for the synthetic text-layer and scanned sets;
then the legibility of rent digits and dates at each, judged on the screen.

### Measurement (2026-12-24, synthetic PDFs only)

40 synthetic contracts of `lease_rag.dev.synthetic.build_set` (seed 7), 3 pages each, A4: 40
text-layer PDFs (120 pages), and the same contracts as scans (32 plain, 96 pages; 8 with
handwritten-style parts, 24 pages). Rendered as A1 renders (pypdfium2 5.15.2, grayscale) and
written by the A1 PNG writer (zlib level 1). Time is render plus write for one page, one
thread, in the development container on a 16-core workstation: **not** the sandbox container
and not the server.

| Set | dpi | Pixels | Median bytes | p95 bytes | Max bytes | Median time | p95 time |
|---|---|---|---|---|---|---|---|
| Text layer | 100 | 827 x 1170 | 25 KB | 31 KB | 32 KB | 4 ms | 7 ms |
| Text layer | 150 | 1241 x 1754 | 48 KB | 59 KB | 63 KB | 8 ms | 13 ms |
| Text layer | 200 | 1654 x 2339 | 71 KB | 89 KB | 94 KB | 13 ms | 21 ms |
| Scan | 100 | 827 x 1170 | 77 KB | 96 KB | 100 KB | 55 ms | 67 ms |
| Scan | 150 | 1241 x 1754 | 148 KB | 185 KB | 193 KB | 80 ms | 100 ms |
| Scan | 200 | 1654 x 2339 | 231 KB | 293 KB | 303 KB | 98 ms | 188 ms |
| Scan, handwritten-style | 100 | 827 x 1170 | 87 KB | 110 KB | 111 KB | 76 ms | 117 ms |
| Scan, handwritten-style | 150 | 1241 x 1754 | 168 KB | 217 KB | 219 KB | 86 ms | 143 ms |
| Scan, handwritten-style | 200 | 1654 x 2339 | 268 KB | 350 KB | 353 KB | 102 ms | 120 ms |

What the numbers say:

- At 150 dpi a scanned page is about 150–170 KB (largest seen: 219 KB), a text-layer page
  about 50 KB. zlib level 6 instead of 1 makes the first pages about 30–35 % smaller (scan at
  150 dpi: about 100 KB); not chosen here, the time cost was not measured.
- Estimate for 1,000 contracts at 150 dpi, every page a scan at 170 KB: 10 pages per contract
  on average gives about 1.7 GB; 30 pages, about 5 GB; the limit of 100 pages for every
  contract, about 17 GB. All are under the 20 GB of OPEN-30 decision 1. The average page count
  of the real contracts is not known.
- Rendering a 100-page scan for viewing adds about 8–15 s to A1 at these times; the A1 limit
  is 300 s. To be measured again in the sandbox container.
- Legibility: the top of one handwritten-style scan was looked at at 100 and 150 dpi; names,
  the contract number and the unit number read without effort at both. The synthetic pages use
  a large, clean typeface, so this says little about small print, stamps or handwriting.

Limits of this measurement: the synthetic scans are cleaner than real scans are likely to be
(noise makes PNG larger), all pages are A4, and no real contract was read (OPEN-7). The 4 MB
cap per page and the 20 GB question stay as they are; the first batch of real documents, when
real data is allowed, is measured before it is loaded.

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

## 10. As built (migration 0035, `feat/page-images`)

| Design | As built |
|---|---|
| A1 renders every page for viewing | `view-NNN.png` for every page at 150 dpi, 8-bit grayscale, the A1 writer. A page larger than 4000 pixels on a side at that resolution is rendered smaller, to fit, so every page still has a picture |
| `A1Page.view` | Required, pattern `^view-[0-9]{3}\.png$`; the loader also requires the name of the page's own number and reads by number only |
| The loader checks without decoding | `ingestion/view_image.py`: opened without following a link; a regular file with one name only; at most 4 MB; signature; one `IHDR` (8-bit grayscale, no interlace, 1 to 4000 pixels a side); then only `IDAT`; one empty `IEND` last; nothing after it. Chunk checksums are not verified and the pixel data is never inflated. Checked before the load and again at the insert (the SHA-256 must be the same) |
| A page without an acceptable picture | The job ends `integrity_mismatch` and nothing is loaded |
| A page picture over 4 MB (follow-up, `fix/page-image-cap`) | A1 renders the page again at 120 dpi, then at 100 dpi, and keeps the first picture under the cap; a page already made smaller to fit the 4000 pixel bound is reduced in the same proportion (0.8, then 0.67). Only a page still over the cap at the last step stops the job: A1 reports `page_image_too_large`, the job ends `failed` (not tried again: the same file gives the same result) and the version is marked `a1_page_image_too_large`, which the "needs attention" screen shows as a sentence that says what to do. A noisy A4 page cannot reach the cap at 150 dpi (about 2.2 MB of pixels); the fallback matters for pages larger than about A3 |
| Storage (OPEN-30, 1) | `app.page_images`: primary key `(document_id, page_number)`, `image bytea` stored out of line without a second compression, checks on size, dimensions, the SHA-256 length and the PNG signature. Foreign keys to the page row (`ON DELETE CASCADE`), the contract (`ON UPDATE CASCADE`) and the document; an index for each; `ENABLE` and `FORCE` row level security |
| Access | `lease_app`: `SELECT` under the text of `contract_pages_app_select`. The loader: insert and update inside its running job; **no** `SELECT` on the image column. `lease_authz_definer`: three identifying columns, to count |
| Same file processed again | The insert changes a row only when the SHA-256 differs |
| Endpoint | `GET /api/contracts/{contract_id}/pages/{page_number}/image`, as section 4. The middleware keeps `Cache-Control: private, no-store` for exactly that value and overwrites any other, as before |
| Audit | One `contract.read` row per served picture, detail `{"operation": "page_image", "page": n}`, with `reason_code` `read_all` when only `contract:read_all` allowed the read. None for a `404` |
| No confirmation without pictures (OPEN-30, 3) | `authz.confirm_contract` (and through it `confirm_renewal`, `confirm_contract_with_terms`) and `authz.confirm_contract_terms` refuse with `no_page_images`; the API answers `409` with `error.code` `no_page_images` |
| Backfill | `authz.request_page_image_backfill(limit)` behind `POST /api/admin/page-images/backfill` (`contract:reprocess`): one `reprocess` job with reason `page_images` per current document without pictures, oldest first; no owner connection and no lifted `FORCE` |
| Storage warning (Architect, 2026-12-24: 15 GB) | The loader measures `pg_total_relation_size('app.page_images')` after a load, at most once an hour, and logs a warning above `LEASE_INGEST_PAGE_IMAGE_ALERT_BYTES` (default 15 GB). **A log line only: nothing is notified, and nothing watches the log yet** |
| Development seed | Each seeded page gets an empty gray placeholder picture, because the seeded documents have no PDF. Without it no seeded contract could be confirmed |

Not built: the frontend panel (section 4, frontend agent); a notification for the storage
warning.

### A1 with 100-page scans (measured 2026-12-24, `fix/page-image-cap`)

Three synthetic PDFs of 100 scanned pages each (JPEG pages, every page goes to OCR, so A1
renders each page at 150 dpi for viewing and at 300 dpi for OCR). `run_a1` in the development
container, pinned to one CPU, no other load:

| File (100 pages) | PDF | A1 time | Peak memory | Page pictures (median / total) | OCR images |
|---|---|---|---|---|---|
| A4, clean scan | 14.9 MB | 19.7 s | 170 MB | 259 KB / 25 MB | 83 MB |
| A4, heavy noise | 16.3 MB | 34.6 s | 202 MB | 1.5 MB / 148 MB | 495 MB |
| A2, heavy noise: every page over the cap at 150 dpi, kept at 120 dpi | 16.6 MB | 83.5 s | 291 MB | 3.7 MB / 365 MB | 511 MB |

The worst case took 28 % of the 300 s limit and 29 % of the sandbox's 1 GB. The limit stays.
Limits of this measurement: it ran in the development container on the developer's machine
with the memory use read from the process, not inside the `stage-a1` service with its limits
enforced, and not on the production machine, whose CPU is not measured yet; the pages are
synthetic. What it also shows: one job can put about 0.9 GB in the scratch volume while it
runs, and a contract of 100 large noisy pages takes about 365 MB of `app.page_images`
(the storage estimate above assumes 170 KB a page).
