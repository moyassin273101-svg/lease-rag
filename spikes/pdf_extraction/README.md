# Spike: Arabic PDF extraction and OCR measurement (P-07, P-07b, P-07c)

**Spike, not production. Delete or replace in Phase 4.** Nothing here is imported by the
application, and none of it is a design decision. It exists to put numbers behind ARCH-1
(`docs/architecture/architecture-and-build-plan.md` section 9). Results:
`docs/spikes/2026-12-pdf-extraction.md`.

## Data rules (these override convenience)

The sample contracts are confidential and the repository is public (CLAUDE.md rule 15, ADR-0005).
Real contracts must not reach any hosted service before OPEN-7 is approved (ADR-0003).

- The sample folder is mounted **read-only**; the work folder is **outside the repository and
  outside any synced folder**. Per-page text, page images, the lexicon, and `pages.csv` are
  confidential and stay in the work folder.
- The container runs with **no network**.
- The script prints no contract text, no file names, and no exception messages. Documents are
  identified by `sha256(file bytes)[:12]`; a failure is logged as error class + document hash +
  page number.
- `summary.json` and every run-log line pass through `guard.py`, which refuses output containing
  Arabic text outside the two counted keywords, an escaped Arabic code point, or (in the summary)
  any string that is not short plain ASCII.
- Only `summary.json` and the run log may be read by an assistant running on a hosted model.
  Never open anything under `text/` or `img/`, `pages.csv`, or `lexicon.txt` with such a tool.
- Nothing from the sample or work folder is ever committed.

## Files

| File | Purpose |
|---|---|
| `Dockerfile` | Pinned base image, Tesseract from Debian, hash-pinned wheels, non-root user |
| `requirements.in`, `requirements.txt` | Direct dependencies; lock with exact versions and hashes |
| `run_spike.py` | The measurement: A0 (pypdf), A1 (pypdfium2), pdfminer.six comparison, classification, OCR proxy, scanned-page metrics, signals, timing |
| `normalize.py` | Arabic normalization and character statistics |
| `classify.py` | Page classification, visual-order heuristics, clause / digit / date signals |
| `metrics.py` | CER, WER, order-independent word recall, percentiles |
| `guard.py` | Output guard for the summary and the run log |
| `tests/test_spike.py` | Unit tests, synthetic strings only |
| `run_followup.py` | P-07b: number fidelity, OCR accuracy for two models, city signal, OCR-every-page timing |
| `order.py` | P-07b: reading-order repair v2 (keeps numbers, dates, Latin runs) and the reading-order gate |
| `fidelity.py` | P-07b: numeric-token comparison between two readings of a page (counts only) |
| `cities.py` | P-07b: Saudi city list (escaped code points) and per-contract city counts |
| `diagnose_numbers.py` | P-07b: counts by token shape that explain the number-fidelity result |
| `tests/test_followup.py` | Unit tests for the P-07b modules, synthetic strings only |
| `city_extract.py` | P-07c: property-section headings, label-anchored city extraction, layout signatures |
| `run_city.py` | P-07c: page text per the ARCH-1 decision, city methods M1–M5, counts only |
| `tests/test_city.py` | Unit tests for the P-07c modules, synthetic strings only |

## Build

```sh
docker build -t lease-spike:p07 spikes/pdf_extraction
```

The lock file was generated inside a container (nothing installed on the host):

```sh
docker run --rm -v "<repo>/spikes/pdf_extraction:/src" -w /src \
  python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 \
  sh -c "pip install pip-tools && pip-compile --generate-hashes --strip-extras \
         --no-emit-index-url --output-file=requirements.txt requirements.in"
```

## Test

```sh
docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=256m \
  --cap-drop ALL --security-opt no-new-privileges --memory 2g --cpus 2 \
  -w /app --entrypoint python lease-spike:p07 -m unittest discover -s tests -v
```

## Run

```sh
docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=1g \
  --cap-drop ALL --security-opt no-new-privileges \
  --memory 8g --memory-swap 8g --cpus 8 --pids-limit 256 \
  --mount "type=bind,source=<sample folder>,target=/in,readonly" \
  --mount "type=bind,source=<work folder>,target=/work" \
  lease-spike:p07 --workers 8
```

Outputs in the work folder: `summary.json` (aggregates, guarded), `run.log` (guarded),
`pages.csv`, `lexicon.txt`, `text/`, `img/` (all four confidential).

## Method in brief

- **A0 (pypdf):** page count; encrypted, JavaScript, embedded-file, OpenAction, and additional-action
  flags; size. Limits are counted, not enforced.
- **A1 (pypdfium2):** per-page text layer, image coverage of the page, rendering at 300 dpi
  (grayscale) for pages that need OCR or are in the proxy sample.
- **Comparison:** pypdfium2 against pdfminer.six on the same pages.
- **Classification:** a page is text-layer if its text has at least 50 letters (Arabic + Latin)
  after normalization and at most 5 % broken characters (U+FFFD, private use); otherwise it needs
  OCR. A text-layer page at least 90 % covered by an image is counted as a likely searchable scan.
- **Visual-order check:** (1) ta marbuta / alef maqsura at word starts against word ends;
  (2) hit-rate of words against reversed words in a lexicon built from the corpus.
- **OCR proxy:** up to 30 born-digital text-layer pages, spread across documents, rendered and
  read by Tesseract (`ara`, `ara+eng`; psm 4 and 6), compared with the text layer after the same
  search normalization. Repeated with seeded synthetic degradation (mild, medium, strong).
- **Scanned pages:** Tesseract word confidence, Arabic-letter ratio, lexicon hit-rate.

## P-07b follow-up

Build as `lease-spike:p07b`. The image adds the Arabic model from `tessdata_best` (tag 4.1.0),
downloaded at build time and checked against a pinned SHA-256; the "best" runs use that model
with Debian's `eng` model. Run with the same hardened flags as above, replacing the last line:

```sh
  --entrypoint python lease-spike:p07b /app/run_followup.py --workers 12
  --entrypoint python lease-spike:p07b /app/diagnose_numbers.py   # after run_followup.py
```

Outputs in the work folder: `summary_b.json`, `summary_b_numbers.json`, `run_b.log` (aggregates,
guarded); `b/text/`, `b/img/` (confidential). `python-bidi` is not used (LGPL v3); `order.py` is
an in-house approximation, not a bidirectional-text implementation.

## P-07c city extraction

Same image (tag `lease-spike:p07c`), same hardened flags, last line:

```sh
  --entrypoint python lease-spike:p07c /app/run_city.py --workers 8
```

Outputs in the work folder: `summary_c.json`, `run_c.log` (aggregates, guarded); `c/text/`,
`c/img/`, `c/signatures.csv` (confidential). City keys, label texts, and layout signatures never
appear in the summary.

## Known limits

The proxy reference is the PDF text layer, not a human transcription, and rendered born-digital
pages are cleaner than real scans; see the report for the full list.
