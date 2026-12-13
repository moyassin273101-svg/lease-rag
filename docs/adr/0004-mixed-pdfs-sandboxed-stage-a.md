# 0004 — Mixed PDFs and a three-step sandboxed Stage A

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (PDF reality); Architect (design) |
| Related | ARCH-10 (resolved here), ARCH-1, finding F-05, [ADR-0003](0003-hosted-models-with-conditions.md), risks R14, R17, tests T16, T22 |

## Context

The contracts are **mixed PDFs**: text-layer pages and scanned pages, possibly in the same file.
P-02 split ingestion into Stage A (parse, no DB credentials) and Stage B (load, `lease_ingest`).
Two questions stayed open (ARCH-10, F-05): where Stage B gets a trusted page count without parsing
the untrusted PDF outside the sandbox, and how the scratch location is handled.

## Decision

**Stage A has three sandboxed steps. None of them holds database credentials.**

| Step | Purpose | Network | Output |
|---|---|---|---|
| **A0 — validate** | Fresh isolated process. Uses a **different PDF library from A1**. Enforces size and page limits | None | `page_count`, `sha256`, flags for encryption / JavaScript / embedded files, file size |
| **A1 — parse / render** | Extracts the text layer per page; renders pages that need OCR to images | None | Per-page text and layout; images for OCR pages |
| **A2 — OCR** | Only for pages that need it | Local OCR: none. Hosted OCR (ADR-0003): egress **only** to the approved endpoint | Per-page OCR text and confidence |

**Page-count cross-check in Stage B.** Stage B compares `A0.page_count` with the pages produced by
A1/A2. On a mismatch the job fails with status `integrity_mismatch`, nothing is loaded, and the job
is flagged for review. Schema bounds and page limits still apply. Because A0 and A1 use different
libraries, one parser being fooled is not enough to pass the check.

**Scratch location.**

- A per-job directory on the ingestion host's local disk; never in the repository or on a network share.
- Owned by a dedicated OS user, mode `0700`. Each Stage A container mounts only its own job's directory.
- Deleted immediately after Stage B commits. After a failure, deleted within 24 hours at most;
  re-runs start again from the stored original PDF.
- Excluded from backups. Contents are never logged.
- Disk encryption on the ingestion host is a **requirement to verify** (CLAUDE.md rule 14), not a
  claim that it is in place.

## Consequences

- ARCH-10 is decided and F-05 is resolved in design; both are verified in Phase 4.
- Test T16 covers A0, A1, and A2 (no DB credentials; network only as specified). New test T22: a
  page-count mismatch between A0 and A1 fails the job and loads nothing.
- Two PDF libraries are needed (selection in the Phase 1 spike, ARCH-1).
- Rendering and OCR per page handle mixed files without a per-file "scanned or not" decision.
- Updated documents: architecture §3, §4, §9; database-security.md §4 (`lease_ingest`), §15, §17;
  the database-security skill.
