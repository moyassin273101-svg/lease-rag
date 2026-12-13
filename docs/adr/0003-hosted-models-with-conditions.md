# 0003 — Hosted LLM, embedding, and OCR services allowed, with conditions

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-11, OPEN-7, OPEN-6, ARCH-1, ARCH-2, ARCH-4, risk R4 |

## Context

OPEN-11 asked whether contract text may leave the network for embedding, generation, or OCR.
Until now the design assumed local tools only. The contracts are confidential and contain personal
data; whether PDPL or a data-residency rule applies is still open (OPEN-7).

## Decision

Contract text **may** be sent to hosted LLM, embedding, and OCR APIs, **on condition that written
legal confirmation under OPEN-7 exists before any real contract is sent**. Until then, only
synthetic or anonymized documents may be sent to a hosted service.

When hosted services are used:

1. Only the chunks or pages needed for the request are sent, never whole collections.
2. The provider's terms exclude training on our data and define a retention period.
3. The provider and region are recorded in an ADR before first use.
4. API keys come only from the environment or a secrets manager. They are never stored in code, in
   the repository, or in logs.
5. Masking of national IDs, IBANs, and phone numbers before sending is evaluated together with OPEN-6.

## Consequences

- ARCH-1 (OCR), ARCH-2 (embedding model), and ARCH-4 (answering LLM) may compare hosted options
  alongside local ones.
- Ingestion OCR (Stage A2, [ADR-0004](0004-mixed-pdfs-sandboxed-stage-a.md)) may have network
  egress, but only to the approved endpoint.
- Risk R4 is accepted in principle by the project lead and stays **blocked** until the written
  legal confirmation (OPEN-7) exists. No document may claim that legal approval exists before it does.
- Provider choice becomes a recorded decision (a new ADR per provider and region).
