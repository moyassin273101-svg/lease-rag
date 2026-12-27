### Page picture over the size cap (follow-up to #78, Medium) — 2026-12-24
- Branch `fix/page-image-cap` from `main` at cf7f48e. No migration, no new dependency.
- Problem: a page whose viewing picture was over 4 MB at 150 dpi made the loader refuse the
  whole job (`integrity_mismatch`), every time: the contract could never be ingested.
- A1 (`ingestion/steps.py`, `view_png`) now renders such a page again at 120 dpi, then at
  100 dpi (`VIEW_DPI_FALLBACK` in `ingestion/view_image.py`) and keeps the first picture
  under the cap. A page already made smaller to fit the 4000 pixel bound is reduced in the
  same proportion, otherwise a lower resolution would change nothing for it.
- Only a page still over the cap at the last step stops the job. A1 reports
  `page_image_too_large`; the loader ends the job `failed` (not retried) and the version is
  marked `a1_page_image_too_large`. The "needs attention" screen shows a sentence for it
  (what happened, what to do) instead of the code. No picture is written for that page.
- The loader's check is unchanged: it still refuses any picture over 4 MB.
- Measured, synthetic pages only: a noisy A4 page is about 2.1 MB at 150 dpi and cannot reach
  the cap; a noisy page of 1000 x 1400 points is 5.8 MB at 150 dpi and 3.7 MB at 120 dpi.
- A1 with 100-page scans against the 300 s limit: 19.7 s (clean A4), 34.6 s (noisy A4),
  83.5 s (noisy A2, every page rendered twice for viewing); peak memory 170 to 291 MB.
  Table and limits of the measurement in `docs/design/page-images-plan.md`, section 10. Not
  measured inside the `stage-a1` service with its limits enforced, nor on the production
  machine.
- Tests: `tests/unit/test_ingestion_stage_a.py` (fallback to 120 dpi, no change under the
  cap, failure at every resolution, the order of the steps), `tests/db/test_ingest_pipeline.py`
  (the job fails for good and marks the version), `frontend/src/screens/Admin.test.tsx`.
- For the Architect to see: (1) the reason is shown on the "needs attention" screen only;
  the upload status of P-23 will need its own closed code for it (the contract in #76 has
  `too_large` for the file size; a page picture that cannot be made small enough is a
  different case and is not in that list yet). (2) Running containers must be rebuilt for
  this to take effect: `stage-a1` and the loader share one image.
- Review of #79 (CodeRabbit, 2026-12-27, after merging main): two threads, both valid and
  fixed in one push. The sentence no longer says "upload it again" (the application has no
  upload until P-23): it asks for a new scan and to contact the system administrator. The
  frontend test now checks the advice too, and that no upload is mentioned.
- Open, from the review body (Minor, not changed here): pictures that now fit after the
  fallback are stored, and the loader checks each picture against 4 MB but not the total
  size of `app.page_images`; the 15 GB warning is a log line only. Admission by total size
  would be a new rule for the Architect to decide (OPEN-30).
