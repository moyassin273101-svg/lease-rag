# Spike report: Arabic PDF extraction and OCR measurement (P-07)

| | |
|---|---|
| Date | 2026-12-13 |
| Question | ARCH-1 in [architecture §9](../architecture/architecture-and-build-plan.md#9-architecture-decisions-open): A0 and A1 PDF libraries, per-page OCR rules, local or hosted OCR |
| Status | Evidence available. **Recommendation: Proposed — for Architect decision** |
| Follow-up | **P-07b** (same date): number fidelity, OCR accuracy for two models, city signal, OCR-every-page cost — [section 14](#14-p-07b-follow-up-repair-the-text-layer-or-ocr-every-page) |
| Follow-up | **P-07c** (same date): label-anchored property-city extraction; city-assignment rule **decided** (15.6) — [section 15](#15-p-07c-label-anchored-property-city-extraction) |
| Code | `spikes/pdf_extraction/` (spike, not production) |
| Data handling | Aggregate numbers only. No contract text, file names, or document hashes appear here ([ADR-0005](../adr/0005-public-repository.md), CLAUDE.md rule 15). The sample was read locally in a container with no network; nothing was sent to a hosted service ([ADR-0003](../adr/0003-hosted-models-with-conditions.md), OPEN-7) |

## 1. Summary

1. **The sample is small: 11 contracts, 99 pages.** 88 pages (89 %) have a text layer and 11 pages
   (11 %) need OCR. One contract is fully scanned, one is mixed, nine are fully text-layer.
2. **Neither text extractor returns Arabic in reading order on these files.** pdfminer.six returns
   every page in visual order (letters reversed inside each line) with presentation-form letters.
   pypdfium2 returns a mix of logical and reversed runs on the same page. This is the main finding:
   text-layer pages cannot be indexed as extracted.
3. **pdfminer.six output is consistently reversed, so it can be repaired.** A simple line reversal
   that keeps numbers and Latin runs produced text with the same word-shape profile as OCR output.
   The clause keyword "البند" was found 0 times in pypdfium2 text and 126 times after the repair.
4. **Local Tesseract looks usable but is not proven.** On the 11 scanned pages, 96 % of the words
   it produced (median) are words that also occur in the text-layer contracts, with a median word
   confidence of 87. The character error rate measured against the text layer is high (median
   0.32), but that figure is dominated by reading-order differences in the reference, not by OCR
   errors; it cannot be used as an accuracy figure.
5. **A0 (pypdf) and A1 (pypdfium2) agree on the page count for all 11 contracts.** No contract is
   encrypted or carries JavaScript, embedded files, or automatic actions.

## 2. Method

Details and thresholds are in `spikes/pdf_extraction/README.md`. In brief:

- A container without network read the sample folder (read-only) and wrote per-page output to a
  work folder outside the repository. Only the guarded `summary.json` and the run log were read to
  write this report.
- **Classification:** a page is text-layer if pypdfium2 returns at least 50 letters (Arabic +
  Latin) after normalization and at most 5 % broken characters; otherwise it needs OCR.
- **Reading-order check:** counts of word shapes that only occur in logical order (the definite
  article at a word start; ta marbuta or alef maqsura at a word end) against their mirrored forms.
  Tesseract output is in logical order by construction and serves as the anchor.
- **OCR proxy:** 30 text-layer pages from 10 contracts, rendered at 300 dpi and read by Tesseract
  with `ara` and `ara+eng`, page segmentation modes 4 and 6. Reference: pdfminer.six text repaired
  to logical order. Both sides get the same search normalization. Repeated with seeded synthetic
  degradation: mild (blur σ = 1 + noise), medium (+ 1–2° rotation + JPEG quality 50), strong
  (+ downscale to 150 dpi).
- **Lexicon:** 1,768 words (3+ letters, seen at least twice) from the repaired text-layer pages.

The method changed twice during the spike. The first run used the pypdfium2 text layer as the OCR
reference and excluded pages flagged as reversed; that flag fired on 86 of 88 pages, which left a
sample of 2 pages and exposed the reading-order problem. The numbers below are from the final run;
a repeat of that run gave identical results apart from timing.

## 3. Corpus

| Measure | Value |
|---|---|
| Contracts | 11 (11 distinct files, no duplicates) |
| Total size | 6.29 MB; per file: median 227 KB, min 154 KB, max 4,217 KB |
| Pages | 99; per contract: median 9, min 5, max 11 |
| Failures | 0 documents, 0 pages, 0 errors in any step |

## 4. Text layer, scanned, mixed

| Measure | Value |
|---|---|
| Text-layer pages | 88 (89 %) |
| Pages needing OCR | 11 (11 %); 10 have no text at all, 1 has fewer than 50 letters |
| Contracts fully text-layer | 9 |
| Contracts fully scanned | 1 (10 pages) |
| Contracts mixed | 1 (1 page needs OCR) |
| Text-layer pages with more Latin than Arabic letters | 1 |
| Text-layer pages that look like a scan with a hidden OCR layer (image covers 90 %+ of the page) | 0 |
| Pages needing OCR because of broken characters | 0 |

Image coverage did not identify scanned pages: on the 11 pages that need OCR, image objects cover
at most 3.5 % of the page. The letter count is the usable signal; image coverage is not.

## 5. A0 and A1 agreement

| Check | Result |
|---|---|
| A0 (pypdf) opened the file | 11 of 11 |
| A0 page count = A1 (pypdfium2) page count | 11 of 11 |
| pdfminer.six page count = A1 page count | 11 of 11 |
| Encrypted / JavaScript / embedded files / OpenAction / additional actions | 0 / 0 / 0 / 0 / 0 |
| Over 50 MB or over 500 pages | 0 |

## 6. Text extraction: pypdfium2 against pdfminer.six

| Measure (99 pages) | pypdfium2 | pdfminer.six |
|---|---|---|
| Pages with text | 89 | 89 |
| Pages at or above the 50-letter threshold | 88 | 88 |
| Characters, total | 251,343 | 243,842 |
| Arabic letters, total | 164,222 | 161,930 |
| Arabic share of letters per page, median | 0.987 | 0.987 |
| Presentation-form letters | 0 | 124,561 (median 77 % of Arabic letters per page; on all 89 pages) |
| Replacement characters (U+FFFD) / private-use characters | 0 / 0 | 0 / 0 |
| Time per page, median / p95 | 2.2 ms / 5.9 ms | 201 ms / 2,784 ms |

The two extractors agree on how much text a page has, so either one supports the text-layer /
needs-OCR decision. They disagree on order: character error rate between them on the same page is
0.70 (median), and only 57 % of the words of one appear in the other.

**Reading order** (word-shape counts over all text):

| Text source | Article at word start (logical) | Article mirrored at word end | Final-only letter at word end (logical) | Final-only letter at word start |
|---|---|---|---|---|
| Tesseract output, proxy pages (`ara+eng`, psm 4) | 3,379 | 8 | 2,249 | 0 |
| pypdfium2 as extracted | 4,201 | 6,278 | 2,419 | 5,005 |
| pdfminer.six as extracted | 0 | 8,953 | 0 | 7,218 |
| pdfminer.six after visual-to-logical repair | 10,993 | 47 | 7,218 | 0 |

**Agreement with OCR** (share of OCR words found in the extracted text, 30 proxy pages, clean
render, `ara+eng` psm 4; median / 90th percentile):

| Text source | Word recall |
|---|---|
| pdfminer.six after repair | 0.84 / 0.89 |
| pypdfium2 as extracted | 0.40 / 0.58 |
| pdfminer.six as extracted | 0.17 / 0.45 |

Reading: pdfminer.six is uniformly in visual order; pypdfium2 reorders some runs and not others;
the repaired pdfminer.six text is in logical order.

## 7. OCR proxy (Tesseract 5.5.0, `tessdata_fast` models)

30 text-layer pages from 10 contracts. Reference: repaired pdfminer.six text. CER = character
error rate, WER = word error rate (both order-sensitive); word recall = share of reference words
found in the OCR output, ignoring order. Medians over 30 pages.

| Degradation | Language | psm | CER | WER | Word recall | Word confidence |
|---|---|---|---|---|---|---|
| clean | ara | 4 | 0.328 | 0.514 | 0.639 | 81.8 |
| clean | ara | 6 | 0.366 | 0.541 | 0.619 | 81.5 |
| clean | ara+eng | 4 | 0.318 | 0.472 | 0.748 | 86.8 |
| clean | ara+eng | 6 | 0.375 | 0.522 | 0.726 | 86.4 |
| mild | ara | 4 | 0.284 | 0.495 | 0.644 | 82.3 |
| mild | ara | 6 | 0.334 | 0.510 | 0.644 | 82.3 |
| mild | ara+eng | 4 | 0.283 | 0.455 | 0.773 | 86.3 |
| mild | ara+eng | 6 | 0.340 | 0.511 | 0.758 | 86.0 |
| medium | ara | 4 | 0.369 | 0.543 | 0.637 | 80.7 |
| medium | ara | 6 | 0.336 | 0.522 | 0.625 | 81.1 |
| medium | ara+eng | 4 | 0.361 | 0.535 | 0.765 | 85.8 |
| medium | ara+eng | 6 | 0.342 | 0.515 | 0.752 | 85.6 |
| strong | ara | 4 | 0.393 | 0.548 | 0.619 | 78.5 |
| strong | ara | 6 | 0.356 | 0.514 | 0.586 | 78.3 |
| strong | ara+eng | 4 | 0.386 | 0.533 | 0.735 | 82.7 |
| strong | ara+eng | 6 | 0.375 | 0.537 | 0.727 | 82.5 |

Spread on clean pages, `ara+eng` psm 4: CER min 0.023, 90th percentile 0.649; word recall 90th
percentile 0.855, max 0.954.

How to read this table:

- **The absolute CER and WER are not OCR accuracy.** On the best pages CER is 0.02; on others it is
  above 0.6 while the same OCR output consists almost entirely of valid corpus words (lexicon
  hit-rate 0.96 median for `ara+eng`, 0.89 for `ara`). Large CER with valid words points to
  line-order and spacing differences between the reference and the OCR output (tables, columns,
  the simple repair), not to misread characters. The spike cannot separate the two.
- **Relative comparisons are usable.** `ara+eng` beats `ara` on every measure and gives clearly
  higher word recall (0.75 against 0.64). psm 4 and psm 6 are close; psm 4 is slightly better on
  clean and mild pages.
- **Degradation had a small effect.** From clean to strong, median word confidence falls from 86.8
  to 82.7 and word recall from 0.75 to 0.74 (`ara+eng` psm 4). Tesseract did not collapse at
  150 dpi with rotation, blur, noise, and JPEG compression.

## 8. Scanned pages (11 pages, no reference text)

| Language | psm | Word confidence, median (min) | Lexicon hit-rate, median (min) | Words per page, median | Pages with no words |
|---|---|---|---|---|---|
| ara | 4 | 84.0 (56.9) | 0.939 (0.503) | 399 | 1 |
| ara | 6 | 84.1 (52.0) | 0.939 (0.576) | 407 | 0 |
| ara+eng | 4 | 87.1 (80.7) | 0.968 (0.790) | 358 | 1 |
| ara+eng | 6 | 86.8 (52.0) | 0.963 (0.853) | 370 | 0 |

- Lexicon hit-rate: share of OCR words (3+ letters) that occur in the text-layer contracts. The
  same words read backwards hit the lexicon 1–2 % of the time, so the rate is not an artifact.
- Arabic share of letters: 1.00 with `ara`, 0.96 with `ara+eng`.
- One page yields no words in psm 4 and one word in psm 6: probably a blank or near-blank page.
- These are proxies. A high hit-rate shows that the output is real vocabulary, not that names,
  amounts, dates, and ID numbers were read correctly; those are exactly the fields that matter.

## 9. Normalization issues found

Text-layer pages (88 pages, 10 contracts; 164,189 Arabic letters, pypdfium2 counts):

| Issue | Characters | Pages | Contracts |
|---|---|---|---|
| Ta marbuta | 6,894 | 88 | 10 |
| Alef with hamza / madda variants | 5,966 | 88 | 10 |
| Diacritics | 3,612 | 86 | 10 |
| Arabic-Indic digits | 1,595 | 74 | 10 |
| Western digits | 8,032 | 88 | 10 |
| Alef maqsura | 759 | 71 | 10 |
| Tatweel | 70 | 30 | 10 |
| Persian digits (U+06F0–U+06F9) | 16 | 8 | 8 |
| Persian letter variants (ya, kaf, ha) | 7 | 4 | 4 |
| Presentation forms | 0 with pypdfium2; 124,561 with pdfminer.six | — | — |
| Replacement, private-use, zero-width or bidi control characters | 0 | 0 | 0 |

- **Both digit systems appear together** on 74 of 88 pages; digit unification is required.
- **Diacritics are common** (86 of 88 pages), more than expected for contracts.
- **Persian code points occur** in small numbers in 8 of 10 text-layer contracts; they are in the
  spike's search normalization and should be in the design's (architecture §4, step 6, does not
  list them).
- **Visual order** is not in the design's normalization list at all and is the largest issue (§6).

Signals for later design (text-layer pages, repaired text):

| Signal | Occurrences | Pages |
|---|---|---|
| Clause keyword "البند" | 126 | 54 |
| Article keyword "المادة" | 217 | 36 |
| Date pattern with a Gregorian-range year (1900–2100) | 184 | 39 |
| Date pattern with a Hijri-range year (1300–1500) | 126 | 27 |
| Year followed by the Hijri abbreviation | 26 | 13 |
| Year followed by the Gregorian abbreviation | 16 | 8 |

On the pypdfium2 text as extracted, "البند" is found 0 times and "المادة" 216 times: clause-aware
chunking on unrepaired text would miss one of the two heading words entirely.

## 10. Timing

One worker process per OCR job, 8 jobs in parallel, Tesseract limited to one thread; a laptop, not
the target host. Median / 95th percentile per page.

| Step | Time |
|---|---|
| A0 validate (pypdf) | 0.2 ms / 0.4 ms (1.8 ms per document) |
| A1 text layer (pypdfium2) | 2.2 ms / 5.9 ms |
| Second extractor (pdfminer.six) | 201 ms / 2,784 ms |
| A1 render at 300 dpi, grayscale | 77 ms / 123 ms |
| A2 OCR `ara`, psm 4 / psm 6 | 3.1 s / 5.2 s and 2.8 s / 5.0 s |
| A2 OCR `ara+eng`, psm 4 / psm 6 | 4.3 s / 7.5 s and 4.0 s / 7.5 s |

OCR dominates. At about 4.3 CPU-seconds per page, OCR of every page of 1,000 contracts of 9 pages
would take about 11 CPU-hours; OCR of only the 11 % of pages that needed it here, a little over
1 CPU-hour. Both figures are extrapolations from 41 pages.

## 11. Versions and licenses

Base image: `python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`
(Python 3.12.16, Debian 13). Licenses read from each installed distribution's own metadata, or
from the Debian copyright file, inside the built image.

| Component | Version | License | Role |
|---|---|---|---|
| pypdf | 7.3.1 | BSD-3-Clause | A0 candidate |
| pypdfium2 | 5.15.2 (PDFium 159.0.8149.0) | BSD-3-Clause / Apache-2.0; the bundled PDFium binary and its third-party parts are under permissive licenses listed in the wheel | A1 candidate |
| pdfminer.six | 20260107 | MIT | Second text extractor |
| pytesseract | 0.3.13 | Apache-2.0 | Tesseract wrapper |
| Pillow | 13.0.0 | MIT-CMU | Images |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | Degradation noise |
| rapidfuzz | 3.14.7 | MIT | CER / WER |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | Transitive (pdfminer.six) |
| cffi / pycparser | 2.1.1 / 3.12 | MIT-0 / BSD-3-Clause | Transitive |
| charset-normalizer | 3.5.3 | MIT | Transitive (pdfminer.six) |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | Transitive (pytesseract) |
| Tesseract (Debian `tesseract-ocr`) | 5.5.0 | Apache-2.0 | OCR engine |
| `tesseract-ocr-ara`, `tesseract-ocr-eng` | 1:4.1.0-2 (`tessdata_fast`) | Apache-2.0 | OCR models |
| Leptonica (Debian `libleptonica6`) | 1.84.1 | Not machine-readable in the Debian copyright file; not verified in this spike | Tesseract dependency |

PyMuPDF was not used (AGPL). No copyleft license was found among the Python packages.

## 12. Limitations

- **Sample size.** 11 contracts out of about 1,000. One fully scanned contract supplies 10 of the
  11 scanned pages; the scanned-page numbers describe that one document. Shares (89 % / 11 %)
  must not be projected onto the corpus.
- **Representativeness unknown.** How the 11 files were chosen is not recorded. The nine
  text-layer contracts behave alike (same visual-order storage), which suggests one producing
  system; other producers in the full corpus may behave differently.
- **The proxy reference is not ground truth.** It is the PDF's own text layer after an
  approximate repair. No page was transcribed by a person. CER and WER absorb line-order and
  spacing differences and overstate OCR error; word recall and lexicon hit-rate understate it for
  rare tokens (names, numbers).
- **The proxy is optimistic about image quality.** Rendered born-digital pages are cleaner than
  real scans, even after synthetic degradation; stamps, signatures, handwriting, and skewed
  photographs are not modeled.
- **The repair is a measurement aid.** Line reversal that keeps numeric and Latin runs is not a
  bidirectional-text implementation: Latin phrases inside Arabic lines, brackets, and table cells
  are not handled.
- **No field-level check.** Whether dates, amounts, names, and ID numbers are read correctly was
  not measured, on text-layer pages or scanned pages.
- **OCR variants not tried:** `tessdata_best` models, preprocessing (deskew, binarization),
  orientation detection, other local engines, any hosted OCR (blocked by OPEN-7).
- **Timing** is from a laptop under parallel load; treat it as an order of magnitude.

## 13. Recommendation for ARCH-1

**Proposed — for Architect decision.**

1. **A0: pypdf.** It opened all files, reported the flags ADR-0004 asks for, costs under 2 ms per
   document, and has a permissive license.
2. **A1: pypdfium2 for page count, per-page classification, and rendering.** Page counts matched
   A0 on all files; rendering at 300 dpi takes about 77 ms per page.
3. **A1 text for text-layer pages: do not use pypdfium2's text as extracted.** Its Arabic is in
   mixed order. Use pdfminer.six text followed by a visual-to-logical step, inside the same A1
   sandbox. pdfminer.six is a different library from pypdf, so the ADR-0004 rule (A0 and A1 use
   different libraries) still holds. Open point for the Architect: the repair needs a real
   bidirectional-text implementation; a library for that was not approved or evaluated in this
   spike. The alternative is to rebuild lines from pypdfium2 character positions (not tried).
4. **Add a reading-order gate.** The word-shape check from §6 is cheap and separated logical from
   reversed text cleanly on this sample. Run it on every page after extraction; a page that fails
   is repaired or sent to OCR, never indexed as is.
5. **OCR rules.** Send a page to OCR when it has fewer than 50 letters after normalization or more
   than 5 % broken characters. Do not use image coverage. Start with Tesseract `ara+eng`, psm 4,
   300 dpi. Treat a page with almost no OCR words as blank, not as a failure.
6. **Local Tesseract: continue with it, do not decide yet.** The scanned-page proxies are good
   (lexicon hit-rate 0.97, confidence 87) and it tolerated degradation, but nothing here measures
   real accuracy. Before deciding: have a person transcribe a small set (about 20–30 pages, scanned
   and text-layer, including dates, amounts, and ID numbers) kept outside the repository, and
   measure CER and field accuracy against it. Evaluate hosted OCR on the same set once OPEN-7 is
   approved, and compare.
7. **Extend the normalization list** (architecture §4, step 6) with visual-order repair and Persian
   letter and digit variants.

## 14. P-07b follow-up: repair the text layer or OCR every page

**Status: evidence for the open part of ARCH-1. Recommendation in 14.9 is Proposed — for
Architect decision.**

Accepted before this follow-up: A0 = pypdf; A1 = pypdfium2 for page count, classification, and
rendering; the OCR rule (fewer than 50 letters or more than 5 % broken characters); Tesseract
`ara+eng`, psm 4, 300 dpi as the starting point. Open: where the text of a text-layer page comes
from — the repaired text layer, OCR of every page, or a hybrid.

### 14.1 What was run

Same sample (11 PDFs, 6.29 MB, 99 pages: 88 text-layer, 11 need OCR), same container rules as
section 2 (no network, read-only root, sample mounted read-only, aggregates only).

- Every page rendered at 300 dpi. Every text-layer page read by Tesseract with two Arabic models
  (`tessdata_fast` from Debian; `tessdata_best` tag 4.1.0), clean and at the three degradation
  levels of section 7. Scanned pages read clean with both models. 726 OCR jobs, 0 errors,
  13 minutes wall clock with 12 workers.
- "Best" means the `tessdata_best` Arabic model together with Debian's (fast) English model;
  only the Arabic best model was approved.
- Text-layer readings compared: pypdfium2 as extracted; pdfminer.six repaired with the P-07
  function (v1); pdfminer.six repaired with the new function (v2, `order.py`).

### 14.2 W1 and W2 — reading-order repair v2 and Persian normalization

`order.py` converts each line from visual to logical order and keeps left-to-right runs as they
are: Western, Arabic-Indic, and Persian digits; decimal and thousands separators; dates in both
part orders; Latin words; e-mail addresses and identifiers. Paired punctuation is mirrored. It is
an approximation, not the Unicode bidirectional algorithm. `python-bidi` was not used: its license
is LGPL v3 (14.8).

Persian ya, kaf, and digits were already mapped to their Arabic and Western forms by the P-07
normalization; P-07b adds unit tests for it. Unit tests cover grouped amounts with decimals, Hijri
and Gregorian dates in both digit scripts, a phone-like digit run, mixed Arabic and Latin lines,
and brackets. 76 tests pass in the container (41 from P-07, 35 new).

Reading-order gate (word-shape evidence from section 6; a page passes with at most 5 % mirrored
forms and at least 5 pieces of evidence):

| Text source | Pass | Fail | Too little evidence |
|---|---|---|---|
| pdfminer.six as extracted (88 text pages) | 0 | 88 | 0 |
| pypdfium2 as extracted (99 pages) | 0 | 89 | 10 |
| pdfminer.six after repair v2 (88 text pages) | **88** | 0 | 0 |

### 14.3 W3 — number fidelity: text layer against OCR

Numeric tokens (digits joined by `. , / : -`, all digit scripts unified) were taken per page from
the repaired text (v2) and from OCR of the same page, and compared as multisets.

| 88 text-layer pages | Tokens in text layer | Found in OCR fast | Found in OCR best | OCR-fast tokens also in text layer |
|---|---|---|---|---|
| All numeric tokens | 2,856 | 50.3 % | 49.2 % | 52.2 % of 2,752 |
| Date-like | 310 | 90.3 % | 77.4 % | 92.4 % of 303 |
| Amount-like (grouped or decimal) | 383 | 69.7 % | 59.3 % | 94.0 % of 284 |
| Integers of 5 or more digits | 174 | 100 % | 97.7 % | 96.7 % of 180 |

- **Pages where text layer and OCR give the same set of numbers: 0 of 88**, with either model.
- The two OCR models agree with each other on 78.6 % of numeric tokens and on 0 of 88 pages.
- Tokens that differ only by reversed characters: 9 (fast) and 11 (best) with repair v2; 2 with
  repair v1. Dates with parts in the opposite order: 0.

Where OCR loses numbers (text-layer tokens found in OCR, by token shape):

| Shape | In text layer | OCR fast | OCR best | Either model |
|---|---|---|---|---|
| 1-digit integer | 911 | 43 % | 46 % | 51 % |
| 2-digit integer | 421 | 51 % | 51 % | 52 % |
| 3-digit integer | 45 | 64 % | 64 % | 64 % |
| 4-digit integer | 32 | 100 % | 100 % | 100 % |
| Joined by a slash, not a date | 400 | 5.5 % | 12 % | 14 % |
| Joined by a hyphen, not a date | 179 | 13 % | 12 % | 15 % |

Ignoring separators altogether (digit runs only), OCR fast reproduces 63.3 % of the 4,637 digit
runs in the text layer, OCR best 61.9 %, either model 67.3 %. So the gap is not only a matter of
how separators are read. The text layer holds 9,643 digits, of which 16.7 % are Arabic-Indic or
Persian; OCR output holds about 8,500 digits, of which 3–4 % are Arabic-Indic. Whether the
Arabic-Indic digits are the ones OCR loses was not measured.

**Do the text-layer readings agree with each other?** Repair v1 and pypdfium2 give the same
numeric tokens on all 88 pages. Repair v2 matches them on 78 pages and on 94.6 % of tokens. All
155 differing tokens are hyphen-joined numbers with their parts in the opposite order (the same
digits, N-M against M-N), on 10 pages. OCR settles few of them: OCR fast supports the v1 /
pypdfium2 order for 11 and the v2 order for 5; OCR best 3 and 2. Every other class — dates,
amounts, long integers, slash-joined tokens, plain integers — is identical in all three
text-layer readings.

Reading: the digits in the text layer come from the PDF's character codes, and three readings
agree on them. OCR is the weaker source for numbers: it misses about 30 % of amount-like tokens
and 10 % of date-like tokens that the text layer holds (fast model), and the best model is worse.
The part order of hyphen-joined numbers in the repaired text is not settled.

### 14.4 W4 — OCR accuracy against the repaired text

All 88 text-layer pages pass the gate with repair v2, so all 88 are used (0 fail). Median
(25th–75th percentile) per page; `ara+eng`, psm 4, 300 dpi.

| Model | Degradation | CER | WER | Word recall | Median word confidence |
|---|---|---|---|---|---|
| fast | clean | 0.329 (0.190–0.574) | 0.501 (0.335–0.745) | 0.753 (0.708–0.797) | 86.6 |
| fast | mild | 0.290 (0.142–0.566) | 0.462 (0.300–0.741) | 0.772 (0.732–0.806) | 85.4 |
| fast | medium | 0.333 (0.247–0.617) | 0.523 (0.421–0.773) | 0.769 (0.723–0.803) | 85.2 |
| fast | strong | 0.335 (0.259–0.591) | 0.533 (0.429–0.757) | 0.742 (0.703–0.785) | 81.5 |
| best | clean | 0.284 (0.145–0.574) | 0.468 (0.312–0.735) | 0.780 (0.730–0.812) | 86.5 |
| best | mild | 0.284 (0.144–0.581) | 0.465 (0.306–0.755) | 0.777 (0.732–0.811) | 85.8 |
| best | medium | 0.345 (0.248–0.607) | 0.539 (0.420–0.772) | 0.771 (0.728–0.810) | 85.4 |
| best | strong | 0.342 (0.262–0.606) | 0.533 (0.424–0.766) | 0.746 (0.707–0.788) | 81.9 |

- The best model gains about 3 points of word recall on clean pages and nothing once the image is
  degraded. It is worse on dates and amounts (14.3) and takes twice as long (14.6).
- About a quarter of the text layer's words are not found in OCR output of the same page, at any
  level. CER and WER still include line-order differences (section 12) and overstate the error;
  word recall does not depend on order.
- Scanned pages (11, one blank): median word confidence 87.1 (fast) and 86.0 (best); lexicon
  hit-rate 0.968 and 0.970. No difference between the models.

### 14.5 W5 — city signal

A list of 65 Saudi cities with spelling variants was matched in each contract's normalized text,
anywhere and within 60 characters after a property or location cue word. Number of contracts by
count of distinct cities:

| Text source | Where | 0 cities | Exactly 1 | 2 or more |
|---|---|---|---|---|
| Repaired text (OCR for scanned pages) | Anywhere | 0 | 3 | 8 |
| Repaired text (OCR for scanned pages) | Near a cue word | 0 | 5 | 6 |
| OCR of every page (fast and best give the same) | Anywhere | 0 | 4 | 7 |
| OCR of every page (fast and best give the same) | Near a cue word | 0 | 4 | 7 |

Every contract names at least one city, but only 3 to 5 of 11 name exactly one. Counting city
mentions, with or without a cue window, does not identify the property's city for most contracts.
Whether the single city found is the right one was not checked (no labels). City names that are
also common words were left out of the list, so the counts are a lower bound.

### 14.6 W6 — cost of OCR on every page

| | Median s/page | 95th percentile | Mean | Projected for 1,000 contracts |
|---|---|---|---|---|
| OCR fast | 6.4 | 11.5 | 6.8 | 17 CPU-hours |
| OCR best | 12.9 | 25.9 | 14.0 | 35 CPU-hours |
| Text-layer path: pdfminer.six + repair v2 | 0.27 | 3.5 | — | about 1 CPU-hour |

Assumptions: 1,000 contracts at the sample mean of 9.0 pages per contract (9,000 pages), one CPU
thread per page, clean pages, laptop CPU with 12 parallel workers. The per-page times are about
twice those of section 10 (8 workers), so contention is part of the figure; treat it as an order
of magnitude. Rendering adds 0.13 s per page. OCR of every page is affordable as a one-time
batch; cost does not decide the question.

### 14.7 Limitations

- **Proxy reference.** OCR is still compared with the PDF's own text layer after an approximate
  repair, not with a human transcription. A token "missing from OCR" is certain only as a
  disagreement; the text layer is taken as the better witness because three readings agree on its
  digits, not because a person checked it.
- **Scanned pages have no reference at all.** The number-fidelity result comes from rendered
  born-digital pages, which are cleaner than scans. On real scans OCR is the only source, and its
  number accuracy there is unknown — more likely worse than better.
- **Sample size and scanned-page share.** 11 contracts; 11 scanned pages, 10 of them from one
  contract. The 89 % / 11 % split must not be projected onto the corpus. The nine text-layer
  contracts behave alike, which suggests one producing system; the 10 pages with hyphen-order
  differences and the city counts rest on very few documents.
- **Hyphen-joined numbers.** Their part order after repair is undetermined (14.3). Without a
  bidirectional-text implementation or a person looking at a few pages, neither v1 nor v2 can be
  called correct.
- **Tokenization.** A number that OCR splits with a space counts as missing; the separator-free
  view (63 %) bounds that effect but does not remove it.
- **City list.** Hand-built, 65 cities, no districts, ambiguous names left out; no ground truth
  for the property city.
- **Not tried:** image preprocessing, other page-segmentation modes for numbers, a digits-only
  second pass, other local engines, hosted OCR (blocked by OPEN-7).

### 14.8 Tools and licenses added

| Component | Version | License | Note |
|---|---|---|---|
| `tessdata_best` `ara.traineddata` | tag 4.1.0, 12,603,724 bytes | Apache-2.0 (repository LICENSE) | Downloaded at image build from the official `tesseract-ocr/tessdata_best` repository; SHA-256 `ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896` pinned in the Dockerfile. The upstream project publishes no checksum, so the pin records the first download (same bytes at tag 4.1.0 and on the default branch) |
| python-bidi | 0.6.12 (inspected, **not used**) | LGPL v3 (package metadata and bundled license files) | Not permissive, so not installed in the image; `order.py` is used instead |

No other dependency was added; `requirements.txt` is unchanged.

### 14.9 Updated recommendation for the open part of ARCH-1

**Proposed — for Architect decision.**

**Hybrid, with the text layer as the primary source: repaired text for text-layer pages, OCR
only as a fallback. Not "OCR every page".**

1. **Text-layer pages: use the repaired text layer.** It passes the reading-order gate on 88 of
   88 pages and its digits are confirmed by three readings. OCR of the same pages loses about a
   quarter of the words, 30 % of amount-like tokens, and 10 % of date-like tokens. For lease
   contracts, numbers are the content that must not be lost.
2. **Fallback to OCR on two triggers only:** the page fails the classification rule (fewer than
   50 letters or more than 5 % broken characters), or the repaired text fails the reading-order
   gate. Mark the source of each page (text layer or OCR) in its lineage.
3. **Do not use "numbers differ from OCR" as a fallback trigger.** No page out of 88 passes that
   check, so it would send every page to the weaker source. If a number check is wanted, compare
   the two text-layer readings (pypdfium2 against repaired pdfminer.six): they agree on 78 of 88
   pages and differ only in hyphen-joined tokens. Use a disagreement to flag the page, not to
   replace its text.
4. **Use the fast Arabic model.** The best model costs twice the time, gains nothing on degraded
   pages, and is worse on dates and amounts.
5. **Treat numbers read by OCR as unverified.** For scanned pages there is no second source.
   Field extraction (rent, dates, ID numbers) from OCR pages needs its own control before it is
   trusted — the human-transcribed set of section 13 item 6, measured at field level, and hosted
   OCR on the same set once OPEN-7 is decided.
6. **Before production, settle the hyphen order.** Either approve and evaluate a permissively
   licensed bidirectional-text implementation, or have the project lead compare a few of the 10
   affected pages with the rendered page locally. Until then keep both readings for
   hyphen-joined tokens out of structured fields.
7. **City (input to the pending decision on a contract's city):** do not derive the property city from city mentions in the text;
   3 to 5 of 11 contracts name exactly one city. It needs either a field taken from the specific
   property clause and confirmed by a person, or a value from outside the PDF.

## 15. P-07c: label-anchored property-city extraction

**Status: decided on 2026-12-13 by the project lead and the Architect — see 15.6. The numbers in
15.2 to 15.5 are the evidence for that decision.**

Question: how often can the *property* city be extracted without ambiguity when contracts come in
mixed layouts?

### 15.1 Method

Same sample (11 PDFs, 6.29 MB, 99 pages) and container rules as section 2.

- **Text (C1).** Per the ARCH-1 decision: repaired pdfminer.six text (repair v2) for pages that
  pass the classification rule and the reading-order gate; Tesseract fast `ara+eng`, psm 4,
  300 dpi for the rest. Result: 88 pages from the text layer, 11 from OCR (none because of the
  gate). Two contracts have OCR pages.
- **Section detection (C2).** 5 groups of property-section headings ("property data", "leased
  property", "unit data", and similar) and 15 groups of other section headings. A heading counts on
  a line of at most 80 characters. The property section runs from its heading to the next heading
  of another section, 40 lines at most. A tighter variant counts a heading only when the line is
  the heading plus at most 12 characters.
- **Label-anchored extraction (C3).** 5 label classes (city, location, national address,
  district, region). A value is a city from the 65-city list of 14.5 within 40 characters after
  the label on the same line, or else at the start of the next line.
- **Methods.** M1 mention anywhere and M2 mention near a cue word (both from P-07b); M3 label
  anywhere; M4 label inside the property section; M5 = M4, else M3.

### 15.2 C4 — layout families

A contract's signature is the set of known headings and label classes that occur in it (11 to 14
of 25 per contract).

| Grouping | Families | Contracts per family |
|---|---|---|
| Identical signature | 6 | 4, 2, 2, 1, 1, 1 |
| Signatures at least 75 % alike | 1 | 11 |

By this vocabulary the sample is one layout family with small variations. It does not contain
visibly different formats, so it cannot answer the question for mixed layouts.

### 15.3 C5 — results per method (contracts out of 11)

| Method | 0 cities | Exactly 1 | 2 or more | "Exactly 1" resting on OCR text only |
|---|---|---|---|---|
| M1 mention anywhere | 0 | 3 | 8 | 0 |
| M2 mention near a cue word | 0 | 5 | 6 | 0 |
| M3 label anywhere | 4 | 7 | 0 | 1 |
| M4 label inside the property section | 11 | 0 | 0 | 0 |
| M5 = M4, else M3 | 4 | 7 | 0 | 1 |

Restricting the labels to the "city" class changes nothing: all 7 contracts with a label hit have
one under a "city" label. The tight heading variant also gives 0 for M4.

Agreement where both sides give exactly one city:

| Compared | Both exactly 1 | Agree |
|---|---|---|
| M4 and M2 | 0 | — |
| M5 and M2 | 2 | 2 |
| M5 and M1 | 1 | 1 |
| M5 and the only city mentioned inside the property sections | 4 | **2** |
| Same, tight heading variant | 3 | 2 |

### 15.4 Why M4 finds nothing

- A property heading is found in 11 of 11 contracts, but 146 times in total (60 with the tight
  variant), with a median section length of 15 lines. In these contracts the heading phrases recur
  inside clause text; they do not mark one form section.
- Every label hit lies under a heading of another section. Counted by the nearest heading above
  the hit: rent (7 contracts), obligations (5), and payment schedule, term, representative (1
  each). One contract also has a hit before any property heading.
- City mentions without a label do occur inside the detected property sections: exactly one city
  in 6 contracts, none in 5.

Reading: the label-anchored step is precise in form (never two cities, 7 of 11 contracts) but
there is no evidence that the city it finds is the property's. Where it can be compared with the
only city named inside the property sections, the two differ in 2 of 4 contracts. One of them is
then a party's or another address's city; which one was not determined, because no page was read
by a person.

### 15.5 C6 — coverage under "exactly one city"

| Rule | Automatic | Admin queue | Of which no city | Of which conflict |
|---|---|---|---|---|
| Exactly one city from M4 | 0 of 11 (0 %) | 11 of 11 (100 %) | 11 | 0 |
| Exactly one city from M5 | 7 of 11 (64 %) | 4 of 11 (36 %) | 4 | 0 |

Of the 7 automatic results under M5, 1 rests on OCR text only (unverified source). Coverage says
nothing about correctness: there are no labels, and 15.4 gives a reason to doubt it.

### 15.6 Decision (2026-12-13)

**Decided by the project lead and the Architect on 2026-12-13.** The formal record (an ADR and
the related open-decision entry) will follow in a later prompt; until then this section and
HANDOFF are the record.

- **Version 1 assigns a city by suggestion plus admin confirmation.** Every new contract starts
  unassigned. The system shows the M5 suggestion, if there is one; an admin confirms or corrects
  it. A bulk-confirmation screen is planned for the initial import.
- **Automatic assignment is built but disabled by default.** It may be enabled only after
  measured precision of at least 99 % on at least 100 contracts whose true property city is known
  (a labelled set kept outside the repository), and then only under the three-signal rule of
  item 3 below: a single label-anchored city, the same single city from an independent signal,
  and text-layer source.
- **Current state: disabled.** The project lead cannot provide labels for the current sample, so
  automatic assignment stays disabled until a labelled set exists or LLM-based field extraction
  is approved (OPEN-7).

The proposal from P-07c that led to this decision, unchanged:

1. **No automatic assignment on this evidence.** The only method with useful coverage (M5, 64 %)
   disagrees with the property-section signal in 2 of the 4 contracts where the two can be
   compared.
2. **Use the extracted city as a suggestion in the admin queue.** Every contract goes to the
   queue; the queue shows the M5 city, if any, for a person to confirm or correct.
3. **If automatic assignment is wanted later, require all of:** exactly one city from the
   label-anchored step; the same single city from an independent signal (M2, or the only city
   inside the property section); and text-layer source, not OCR. On this sample that covers at
   most 2 of 11 contracts.
4. **Before any automatic rule: measure precision.** The project lead records the true property
   city for the sample contracts (kept outside the repository); the methods are then scored
   against it. The same set should include contracts in visibly different layouts.
5. **Do not build on section detection by heading words** for these layouts. A property section
   needs a structural anchor (a numbered clause, a table, a form field), to be designed after
   looking at real layouts with the project lead.

### 15.7 Limitations

- **11 contracts, no ground truth.** Not one extracted city was checked against the real property
  city. All counts measure ambiguity, not correctness.
- **Mixed layouts are not in the sample.** One layout family (15.2); nine text-layer contracts
  that behave alike, one scanned, one mixed. Results for other formats are unknown.
- **Lower-bound city list.** 65 cities, ambiguous names left out, no districts or villages. A
  property in a place outside the list gives "no city" or, worse, only the other party's city.
- **Vocabulary built without seeing the contracts.** Headings and labels are generic guesses;
  the data rules forbid reading the text. Real labels may differ, and 4 contracts have no
  recognized city label followed by a city.
- **Line structure.** Extraction depends on the line order that pdfminer.six and the repair
  produce; a value before its label, or in another table cell, is missed.
- **OCR pages.** Two contracts depend on OCR text; label and city spellings there are unverified.
