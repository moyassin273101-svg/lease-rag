# Architecture Decision Records

An ADR records one decision that has been **made**: what was decided, why, and what follows from
it. Open questions stay in the open-decision tables until they are answered:

- business decisions: `OPEN-n` in [database-security.md §16](../security/database-security.md#16-open-business-decisions)
- architecture decisions: `ARCH-n` in [architecture-and-build-plan.md §9](../architecture/architecture-and-build-plan.md#9-architecture-decisions-open)

Once an `OPEN-n` or `ARCH-n` item is decided, write an ADR, reference it from the open-decision
table, and record it in `HANDOFF.md` §4.

## Rules

- File name: `NNNN-short-title.md`, numbered in order (`0001-…`, `0002-…`).
- An accepted ADR is not rewritten. To change a decision, write a new ADR that supersedes it and
  set the old one's status to `Superseded by NNNN`.
- Security decisions must not contradict `docs/security/`. If they need to change, the security
  document is updated in the same pull request, with a security review.
- No secrets, contract text, or personal data.

## Index

| ADR | Title | Status | Related |
|---|---|---|---|
| [0001](0001-single-organization.md) | Single organization | Accepted | OPEN-1 |
| [0002](0002-department-based-access.md) | Department-based access model | Superseded in part by 0008 (department scope) | OPEN-2, OPEN-3 |
| [0003](0003-hosted-models-with-conditions.md) | Hosted LLM / embedding / OCR allowed with conditions | Accepted | OPEN-11, OPEN-7 |
| [0004](0004-mixed-pdfs-sandboxed-stage-a.md) | Mixed PDFs and three-step sandboxed Stage A | Accepted | ARCH-10 |
| [0005](0005-public-repository.md) | Public repository | Accepted | Finding F-09, risk R18 |
| [0006](0006-contract-lifecycle-renewals.md) | Contract lifecycle: renewals and history | Accepted | OPEN-5 |
| [0007](0007-folder-sync-microsoft-graph.md) | Ingestion source: folder sync through Microsoft Graph | Accepted | OPEN-17, OPEN-18, OPEN-19, ARCH-8 |
| [0008](0008-city-based-access.md) | City-based access | Accepted | OPEN-2, OPEN-20, OPEN-21, ARCH-11 |
| [0009](0009-text-extraction-and-ocr-pipeline.md) | Text extraction and OCR pipeline | Accepted | ARCH-1 |
| [0010](0010-right-sized-scalability.md) | Right-sized scalability for v1 | Accepted; decision 1 set aside for the first deployment by 0016 | OPEN-22, ARCH-9 |
| [0011](0011-v1-technology-stack-and-repository-layout.md) | v1 technology stack and repository layout | Accepted | ARCH-6 |
| [0012](0012-authentication.md) | Authentication: generic OpenID Connect, pre-provisioned users only, Entra ID required for real contracts | Accepted; amended by 0015 (decision 3) | OPEN-14 |
| [0013](0013-local-embedding-model.md) | Local embedding model: multilingual-e5-small (MIT, 384 dims), hybrid keyword 1.0 / vector 0.7, verified files, no hosted call | Accepted | OPEN-7, F-96 |
| [0014](0014-chat-model.md) | Chat model: one hosted OpenAI-compatible adapter (Gemini, OpenRouter, xAI by configuration); local LLM rejected for now (latency, memory); synthetic data only until OPEN-7 | Accepted | OPEN-7 |
| [0015](0015-interim-password-login-and-user-import.md) | Interim password login for go-live (pending the CEO's written risk acceptance) and the user import from the employee sheet | Accepted, conditional | OPEN-14, OPEN-16, OPEN-25 |
| [0016](0016-hosting-oci-single-vm.md) | Hosting: Oracle Cloud Infrastructure in Riyadh, one VM with Docker Compose; secrets in OCI Vault; backups copied to Jeddah | Accepted (hosting: project lead, 2026-12-24; design decisions 4 to 9: Architect, 2026-12-27); the access option and the certificate wait for the project lead | OPEN-12, OPEN-7, OPEN-8, OPEN-10 |

## Template

```markdown
# NNNN — <Title>

| | |
|---|---|
| Status | Proposed · Accepted · Superseded by NNNN · Rejected |
| Date | YYYY-MM-DD |
| Deciders | <names / roles> |
| Related | OPEN-n, ARCH-n, other ADRs |

## Context

What problem or question this answers, and the constraints that apply
(security rules, business decisions, measured data).

## Decision

What was decided, stated so it can be checked.

## Consequences

What becomes easier, what becomes harder, what new work or risk follows,
and which documents or rules change as a result.
```
