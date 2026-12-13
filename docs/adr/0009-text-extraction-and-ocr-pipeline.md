# 0009 — Text extraction and OCR pipeline

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Architect (design); project lead |
| Related | ARCH-1, OPEN-7, [ADR-0003](0003-hosted-models-with-conditions.md), [ADR-0004](0004-mixed-pdfs-sandboxed-stage-a.md); findings F-16, F-17, F-21, F-22, F-23 |

## Context

ARCH-1 asked which libraries Stage A uses, when a page goes to OCR, and whether text-layer pages
are read from the text layer or by OCR. The Phase 1 spike measured this on 11 sample contracts
(99 pages) — [spike report §13](../spikes/2026-12-pdf-extraction.md#13-recommendation-for-arch-1)
and [§14](../spikes/2026-12-pdf-extraction.md#14-p-07b-follow-up-repair-the-text-layer-or-ocr-every-page):

- Neither extractor returns the Arabic text layer in reading order (F-16); pdfminer.six text after
  the reading-order repair passes the reading-order gate on 88 of 88 text pages.
- Text layer and OCR give the same set of numbers on 0 of 88 pages; OCR misses about 30 % of
  amount-like and 10 % of date-like tokens (F-22). The `tessdata_best` model does not help.
- The part order of hyphen-joined numbers differs between repair v2 and repair v1 / pypdfium2 (F-23).

## Decision

1. **A0 = pypdf** (validation). **A1 = pypdfium2** for page count, per-page classification, and
   rendering. The two differ, as ADR-0004 requires.
2. **Hybrid text source, text layer first.** For a text-layer page the text is the pdfminer.six
   text layer after reading-order repair v2, produced inside the A1 sandbox.
3. **OCR only as a fallback**, for a page that fails the classification rule (fewer than 50
   letters after normalization, or more than 5 % broken characters) or whose repaired text fails
   the reading-order gate. OCR is Tesseract, fast models, `ara+eng`, page-segmentation mode 4,
   300 dpi, run locally.
4. **Lineage.** Each page stores its text source (`text_layer_repaired` or `ocr`) and, for OCR
   pages, the OCR confidence.
5. **Numbers read by OCR are unverified.** Extracted fields from OCR pages carry an unverified
   flag; an answer based on them says so; Family B tools expose the flag.
6. **Hyphen-joined numbers** follow the part order on which repair v1 and pypdfium2 agree.
7. **Normalization** adds Persian yeh and keheh and Persian digits to the list in architecture §4
   (F-21).

## Consequences

- Text-layer pages keep the numbers of the PDF itself; OCR is confined to pages that have no
  usable text layer.
- Scanned pages have no second source. Field-level accuracy of OCR numbers is **open** (F-22,
  F-17): revisit with hosted OCR once OPEN-7 is decided, or with a human-transcribed set.
- The reading-order repair is an approximation, not a full bidirectional-text implementation
  (F-16). The per-page gate monitors it; a page that fails goes to OCR, never into the index as is.
- Hosted OCR is not part of this decision; ADR-0003's conditions still apply to it.
- pdfminer.six joins the A1 sandbox as a third PDF library. Dependencies are approved by name
  when Phase 2 and Phase 4 start; this ADR decides the approach, not the dependency list.
- New test: T32 (fields from OCR pages carry the unverified flag).
- Updated documents: architecture §4, §5, §9 (ARCH-1 decided); `docs/security/database-security.md`
  §15; `HANDOFF.md`.
