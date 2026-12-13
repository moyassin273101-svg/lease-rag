# 0007 — Ingestion source: folder sync through Microsoft Graph

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-13 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-8, OPEN-12, OPEN-17, OPEN-18, OPEN-19, ARCH-8, ARCH-9, [ADR-0004](0004-mixed-pdfs-sandboxed-stage-a.md), [ADR-0006](0006-contract-lifecycle-renewals.md), [ADR-0008](0008-city-based-access.md) |

## Context

The project lead decided that version 1 takes contracts from a folder by **automatic sync**. The
folder's location is not decided; SharePoint is recommended (OPEN-17). IT approval is obtainable
(OPEN-18). The earlier design assumed a user uploads each contract through the API and the
ingestion job acts as that user.

## Decision

1. **Source.** Microsoft Graph delta queries on **one** document library or folder. A SharePoint
   library is recommended; a personal OneDrive is discouraged. The local sync client is never the
   source.
2. **Credentials.** One Azure application with `Sites.Selected`, granted **read** on that one
   site or library only. It authenticates with a certificate held in the secrets manager (OPEN-12).
   The system never writes to or deletes from the source.
3. **Stored per document:** the source item id, eTag, path, last-modified time and last-modified-by
   as reported by Graph, and the SHA-256 of the content. The fetched file is kept in the system's
   own document store (location: OPEN-8), so the system does not depend on the source keeping it.
4. **Events.**

   | Event in the source | Action |
   |---|---|
   | File added | New ingestion job |
   | Content hash already known | Ignored, logged |
   | Content of a known item changed | New document version under the same contract; contract flagged (ADR-0006) |
   | Moved or renamed | Metadata updated only. A city is never derived from a path |
   | Deleted | Contract flagged `source_missing` and an admin is notified. **No data is deleted** |
   | Outside the configured folder | Ignored |

5. **Service principal.** Sync jobs run as a service principal (a non-person user, for example
   `svc_sync`) that holds only ingestion permissions (for example `contract:ingest`) and never
   `contract:read_all`. Its rows are reachable through a least-privilege RLS branch limited to the
   in-flight, unassigned rows it creates ([ADR-0008](0008-city-based-access.md)). This answers the
   first part of ARCH-8; what remains is recorded there.
6. **Provenance.** Source path and last-modified time are shown with citations.
7. **Stage A is unchanged** ([ADR-0004](0004-mixed-pdfs-sandboxed-stage-a.md)): fetched files are
   untrusted input and go through the sandboxed steps. The process that talks to Graph holds no
   more than it needs: the Graph credential and the ingestion database role.

## Consequences

- No per-user upload in version 1; the acting identity of an ingestion job is the service
  principal, not a person. The earlier rule "a job runs as its `submitted_by` user" now means the
  service principal for sync jobs (ARCH-9 updated).
- **Poisoning risk.** Anyone who can write to the source folder can insert a document into the
  system. Controls: restrict write permission on the folder (OPEN-19), provenance on every
  document and citation, audit, the Stage A sandbox, and treating retrieved text as untrusted.
  Recorded as risk R19.
- A deletion in the source cannot remove contract data; removal stays the separate audited
  operation of OPEN-5.
- A new contract has no city until an admin confirms one (ADR-0008); until then normal users do
  not see it.
- New open items: folder location (OPEN-17), IT approval for the Graph application (OPEN-18), who
  may write to the source folder (OPEN-19).
- New tests: T29 (source deletion never deletes data), T30 (duplicate hash ignored), T31 (the
  service principal cannot read assigned contracts), T33 (changed content creates a new version).
- Updated documents: `docs/security/database-security.md` §4, §5, §11, §15–§17; architecture §3,
  §4, §5, §9.

## Addendum

- 2026-12-13 (P-09, decisions on findings F-32, F-33, F-34):
  - **No per-user upload in version 1** — confirmed. Contracts enter only through the folder sync.
  - **The service principal's RLS branch is job-scoped, not city-scoped.** This replaces the words
    "limited to the in-flight, unassigned rows it creates" in decision 5. The service principal may
    read and write a contract's rows only while an open ingestion job, claimed by the worker,
    exists for that contract; no job, no access. Jobs are opened by sync events (new file, new
    content version, rename, `source_missing`) or by an admin through
    `authz.request_reprocess(contract_id, reason)` (a permission such as `contract:reprocess`;
    audited). Bulk re-processing after a model change is an admin-requested batch of jobs. A job
    keeps running if its contract is assigned or moved meanwhile; derived rows follow through the
    composite foreign key cascade. The service principal never holds `contract:read_all`, never
    reads chat tables, and never reads a contract without an open job. ARCH-8 is decided.
  - **The sync is split into two processes.** This replaces the last sentence of decision 7.
    The **fetcher** holds the Graph certificate, has egress only to Microsoft Graph endpoints, and
    has no table access: its database role may only `EXECUTE` `ingest.enqueue_document(...)`
    (`SECURITY DEFINER`, `NOLOGIN` owner, pinned `search_path`), which records the document
    reference and provenance and opens a job. The **loader** (Stage B) holds the `lease_ingest`
    database credentials, no Graph credential, and has no internet egress. Stage A is unchanged.
  - New tests T36–T39; T17 and T31 reworded; risks R23, R24.
    See [database-security.md §4, §5.4](../security/database-security.md#4-database-roles-and-privileges).
