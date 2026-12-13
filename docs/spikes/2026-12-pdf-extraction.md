# Spike report: Arabic PDF extraction and OCR measurement (P-07)

| | |
|---|---|
| Date | 2026-12-13 |
| Question | ARCH-1 in [architecture §9](../architecture/architecture-and-build-plan.md#9-architecture-decisions-open): A0 and A1 PDF libraries, per-page OCR rules, local or hosted OCR |
| Status | Evidence available. **Recommendation: Proposed — for Architect decision** |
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
