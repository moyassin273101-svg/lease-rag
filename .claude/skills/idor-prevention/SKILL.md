---
name: idor-prevention
description: IDOR / BOLA prevention rules for Lease-RAG. Read before writing or reviewing any endpoint, repository method, background job, file download, or LLM tool that accepts an object identifier.
---

# IDOR / BOLA prevention

IDOR (Insecure Direct Object Reference), called BOLA in the OWASP API Top 10, happens when the
server uses an ID from the request to fetch an object without checking that this user may access
that object. In this system the object is usually a contract or something derived from one, and
"may access" means: the contract's city is one of the user's cities, or `contract:read_all` for
reads (`docs/adr/0008-city-based-access.md`). A contract with no confirmed city yet sits in the
reserved `UNASSIGNED` city, which no user can hold.

## Core rule

**An identifier is a lookup key, never a credential.** Contract UUIDs, contract numbers, city IDs,
chunk IDs, source item ids, source paths, file names, and session IDs grant nothing. A
client-supplied `city_id` is ignored; the user's cities come from the `user_cities` table, and a
contract's city only from an admin-confirmed assignment.

## Checklist for every ID that enters the system

- [ ] The user identity comes from the verified session, not from the request.
- [ ] The lookup goes through a repository method that requires user context. There is no
      unscoped `get_by_id(id)`.
- [ ] The query runs inside a transaction with the RLS context set.
- [ ] Not found and not authorized produce the same `404`, same body, no "forbidden" hint.
- [ ] The response contains no fields from objects the user cannot access (including in nested
      or related data).

## What may appear in a URL

- Paths and query strings carry **opaque identifiers only** (UUIDs, page numbers, paging cursors).
  They are logged, so they must mean nothing by themselves — and an ID is never proof of access.
- **User-supplied text never goes in a URL** (decided P-11b): chat questions, search terms, tenant
  or building names, contract numbers typed by a user. It travels only in the request body
  (`POST`). The access log records the path; a question in a query string would put contract
  content and personal data into logs, browser history, and proxy logs.

## Places IDOR hides

| Place | What to check |
|---|---|
| Child objects | Chunk, page, field, document file, chat message: authorize through the parent contract or owning user |
| Lists, search, autocomplete | Filtered by access, including counts and facets |
| Vector search | Runs under RLS; the service re-checks results before use |
| Bulk endpoints | Every ID in the list is checked |
| Writes | Updating, moving, or linking requires access to the source **and** the target; assigning or changing a contract's city and linking a renewal only through the `authz` functions |
| Renewal chains | History mode checks every contract of the chain on its own; hidden ones are neither returned nor counted (ADR-0006) |
| Unassigned contracts | Invisible to normal users by ID, number, search, and counts until an admin confirms the city |
| File downloads | Same check as the API. No guessable or permanent storage URLs |
| Chat history | Sessions belong to one user. Citations are re-checked when read |
| Background jobs, exports | Run as the requesting user, not with broader access. Ingestion runs as the service principal, which reaches a contract only while an open job exists for it; the fetcher has no table access (ADR-0007) |
| LLM tools | IDs in tool arguments are untrusted. The acting user is fixed by the server |
| Error messages | No difference in text or status that reveals existence |
| Alternate keys | Contract number, file hash, external reference: same checks as the UUID |

## Not a defence

- UUIDs instead of sequential integers. They slow guessing; they do not authorize.
- Hiding the ID in the frontend.
- A check done in another endpoint earlier in the user's flow.

## Tests required

For each object type and each endpoint that takes an ID:

1. A user holding only city A requests an object of city B, or of an unassigned contract (or
   another user's chat) → `404`.
2. Compare with a random non-existent ID → identical status and body.
3. Repeat using alternate keys (contract number).
4. Repeat for update and delete.
5. Repeat for child objects fetched directly by their own ID.
6. Bulk request mixing own and foreign IDs.
7. Same checks at SQL level as `lease_app` with user A's context.

A finding here is **Critical** when it exposes contract content, otherwise **High**.
