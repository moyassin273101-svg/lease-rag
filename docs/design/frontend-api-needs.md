# Frontend API needs (P-14F)

| | |
|---|---|
| Status | Open — the admin and chat screens exist on typed mocks; the backend endpoints below do not exist yet |
| Scope | Frontend screens only. This document is a request to the backend; it changes no API code |
| Built against | The API as it exists at `e41b556` (`/me`, `/contracts`, `/contracts/{id}`) |

The screens under `frontend/src/screens` call the real API where an endpoint exists and a typed
mock under `frontend/src/mocks` everywhere else. Each mocked screen shows a visible **mock** badge.
When an endpoint below is implemented, the screen switches to an `src/api/*` client and the badge
and the mock are removed.

The server remains the only authority. The frontend uses `GET /api/me` permissions only to hide
menu items and screens; every endpoint below must re-check the permission and the user's city
scope (CLAUDE.md rules 1, 4–6). Missing, forbidden, and malformed identifiers must keep returning
the same `404` body.

## 1. Endpoints the frontend already uses

| Method | Path | Permission | Used by |
|---|---|---|---|
| GET | `/api/me` | session | Session, menu, account panel. The response already carries `permissions` |
| GET | `/api/contracts` | `contract:read` | Contracts screen; keyset cursor |
| GET | `/api/contracts/{contract_id}` | `contract:read` | Not used by a screen yet |
| POST | `/api/auth/dev-login`, `/api/auth/logout` | development / session | Login screen, logout |

## 2. Admin — pending city queue

**`GET /api/admin/pending-contracts`** — permission `contract:assign_city`.

Returns contracts in the reserved `UNASSIGNED` city, oldest first, with the stored suggestion.
The suggestion is data only and is never an access decision.

```json
{
  "items": [
    {
      "id": "uuid",
      "contract_number": "SYN-1001",
      "page_count": 12,
      "received_at": "2026-12-10",
      "suggestion": {
        "city": { "id": "uuid", "code": "RIYADH", "name": "Riyadh", "name_ar": "الرياض" },
        "confidence": 0.82,
        "method": "label_match"
      }
    }
  ],
  "next_cursor": null
}
```

`suggestion` is `null` when no suggestion exists. The list must not include contracts the caller
cannot see, and must not reveal a city the caller could not otherwise see. The UI shows no total.

**`GET /api/cities`** — permission `contract:assign_city` **or** `city:manage`.

The assignable city list for the queue's select (the reserved system city excluded, or marked and
excluded by the client). Same `CityOut` shape as `/me`.

**`POST /api/admin/contracts/{contract_id}/city`** — permission `contract:assign_city`.

Body `{ "city_id": "uuid" }` (never in the query string). Calls `authz.assign_contract_city` in
the caller's context. Suggested responses:

- `204` on success;
- one `404` for unknown contract, forbidden contract, contract not in `UNASSIGNED`, unknown city,
  and system city — the frontend will remove the row only on success;
- `409` if a concurrent confirmation already assigned the contract (or the same `404`; the backend
  decides, the frontend only needs one documented behaviour).

The audit row (`contract.assign_city`, `confirmed` / `corrected` / `no_suggestion`) is written by
the `authz` function, not by the frontend. The frontend sends no user, role, permission, or
"assigned by" value.

## 3. Admin — city list

**`GET /api/admin/cities`** — permission `city:manage`.

```json
{
  "items": [
    {
      "id": "uuid",
      "code": "RIYADH",
      "name": "Riyadh",
      "name_ar": "الرياض",
      "is_system": false,
      "variants": ["الرياض"],
      "contract_count": 4
    }
  ]
}
```

The reserved `UNASSIGNED` city is included with `is_system: true` so the screen can label it, or
excluded if the backend prefers; the frontend shows the label only. `contract_count` is a count of
contracts the caller may see, or the backend may omit the field if that count would cross the city
scope.

**`POST /api/admin/cities`** — permission `city:manage`. Body
`{ "code": "…", "name": "…", "name_ar": "…" }`; `authz.add_city` writes the audit row.

**`POST /api/admin/cities/{city_id}/variants`** — permission `city:manage`. Body
`{ "variant": "…" }`; `authz.add_city_variant`. The system city is refused.

The screens do not offer these two actions yet; they are listed so the API can be built once.

## 4. Admin — users and their cities

**`GET /api/admin/users`** — permission `user:manage` **or** `user:manage_cities`.

```json
{
  "items": [
    {
      "id": "uuid",
      "display_name": "…",
      "username": "…",
      "is_active": true,
      "cities": [{ "id": "uuid", "code": "RIYADH", "name": "Riyadh", "name_ar": "الرياض" }],
      "roles": ["administrator"]
    }
  ]
}
```

No e-mail address, external subject, token, or other credential is needed by this screen.

**`POST /api/admin/users/{user_id}/cities`** and **`DELETE
/api/admin/users/{user_id}/cities/{city_id}`** — permission `user:manage_cities`; body
`{ "city_id": "uuid" }` for the grant. `authz.grant_city` / `authz.revoke_city` enforce no
self-grant, no system city, and the audit row. The screen is read-only for now.

## 5. Chat

**`POST /api/chat`** — permission to be defined.

The question travels in the JSON body only: `{ "question": "…" }`. It is never in the URL, a query
string, or a path. The endpoint must enforce the caller's city scope for every contract the answer
uses and must not return text from a contract the caller may not read.

Streaming protocol is not decided. The frontend is ready for one of:

- `text/event-stream`, events `delta` (`{ "text": "…" }`), `citations`
  (`{ "items": [{ "contract_id", "contract_number", "page" }] }`), `done`, `error`;
- or newline-delimited JSON with the same event objects.

The frontend renders text in pieces and shows a streaming cursor until `done`. A non-streaming
JSON answer with the same fields also fits, but the screen would then show all text at once.

**Permission:** the permission catalogue currently has no `chat:query`, although the design
documents list it as an example. The frontend gates the chat menu on `contract:read` /
`contract:read_all` as a presentation stand-in. The backend should either add a `chat:query`
permission (and return it from `/me`) or state that `contract:read` is the chat permission
(HANDOFF finding F-69).

## 6. Contract page panel (citations)

**`GET /api/contracts/{contract_id}/pages/{page_number}`** — permission `contract:read`.

```json
{ "contract_number": "SYN-1001", "page_number": 4, "text": "…" }
```

Used by a citation chip. The same scoping as `/contracts/{id}` applies: a contract the caller may
not see, a missing page, a malformed UUID, and a page outside the document all return the same
`404`. The page text is as sensitive as the contract; no excerpt is cached by the frontend beyond
the open panel, and the panel is closed by Escape or its close button.

## 7. Mocks and their files

| File | Stands in for | Screen |
|---|---|---|
| `frontend/src/mocks/admin.ts` | `GET /api/admin/pending-contracts`, `GET /api/cities`, `POST /api/admin/contracts/{id}/city`, `GET /api/admin/cities`, `GET /api/admin/users` | Pending queue, city list, users |
| `frontend/src/mocks/chat.ts` | `POST /api/chat` (streamed) and `GET /api/contracts/{id}/pages/{page}` | Chat and contract page panel |
| `frontend/src/mocks/search.ts` | `POST /api/search` (§9) | Search |

Since P-15F the screens reach the mocks only through typed ports in `frontend/src/ports/`
(`AdminPort`, `ChatPort`, `SearchClient`). A port loads its mock with a dynamic import guarded by
`import.meta.env.DEV`, so a production build contains no mock module and no `SYN-` value; there
the screen says «غير متاح بعد» (not available yet). `frontend/src/test/bundle.test.ts` (also
`npm run check:bundle`) builds the application in production mode and fails if any mock module
or `SYN-` value reaches the bundle. Replacing a mock is a one-file change: an `src/api/*` client
that implements the port.

All mock values are synthetic: contract numbers start with `SYN-`, users are labelled
`(تجريبي)` / "(mock)", and no real contract text or personal data appears (CLAUDE.md rule 15).

## 8. Presentation rules already implemented

- Menu items and admin tabs follow the permission codes returned by `/me`; no role name is tested
  in the frontend.
- `contract:read_all` shows the contracts and chat menu items; the admin menu needs at least one
  of `contract:assign_city`, `city:manage`, `user:manage`, `user:manage_cities`.
- Direct navigation to a screen the permissions do not suggest shows a "no permission" panel; the
  server still decides, so this is not a security control.
- No user text is ever placed in an address. The chat question and the search query are POST
  bodies; neither goes into the history state or the document title.
- All mock data carries a visible **mock** badge (`role="note"`).
- Dates are Arabic with Arabic-Indic digits; contract numbers stay left-to-right identifiers.
- `GET /api/contracts/{id}` (P-15F): the detail screen sends only an ID of UUID form; any other
  value shows the same «العقد غير موجود أو لا تملك صلاحية الوصول إليه» view as a `404`, without a
  request. `401` returns to the login screen, `429` asks the user to wait (no automatic retry),
  any other error shows a generic message with the `request_id` (from `X-Request-ID` or the
  error body) and nothing else from the response.

## 9. POST /api/search

**Status: implemented by PR #17** (`src/lease_rag/api/search.py`). The frontend calls it through
`frontend/src/api/search.ts` (`RealSearchClient`, the `SearchClient` port in
`frontend/src/ports/search.ts`) in every build; a development server started with
`VITE_SEARCH_MOCK=1` uses `frontend/src/mocks/search.ts` instead. The response is checked field by
field: a missing, mistyped, or unknown field makes the whole answer an error. Highlight offsets
must be integers; a range outside the snippet is dropped, not treated as an error.

**`POST /api/search`** — permission `contract:read` or `contract:read_all` (the frontend shows the
menu item for either; the server decides). Results only from contracts the caller may see, under
the same city scope and RLS as `/contracts`.

Request body (JSON; the query is never in the URL):

```json
{ "query": "string, 1–500 characters after trimming", "limit": 10 }
```

`limit` is optional, an integer from 1 to 20 (default 10). Unknown fields are rejected with `422`.

Response:

```json
{
  "results": [
    {
      "contract_id": "uuid",
      "contract_number": "SYN-2001",
      "city_name": "الرياض",
      "page": 3,
      "snippet": "plain text",
      "highlights": [{ "start": 12, "end": 18 }],
      "newer_version_pending": false
    }
  ],
  "request_id": "string"
}
```

- `snippet` is plain text. The frontend renders it as text only and never as HTML; markup in a
  snippet is shown literally.
- `highlights` are offsets into `snippet` in UTF-16 code units (JavaScript string indexes),
  `start` inclusive, `end` exclusive. An `end` past the snippet is clamped to its length; negative,
  inverted, empty, overlapping ranges, and edges that would split a surrogate pair are ignored.
- No score is returned or shown. No total is returned.
- Errors use the existing error body. `401` returns to sign-in; `429` asks to wait, with no automatic
  retry; `422` says the query is not valid; other errors show the request ID. Error messages never
  repeat the query.
- `city_name` is the Arabic name. The rate limit is 30 searches per user and minute (Architect
  decision, HANDOFF §4).
- **Backend (P-14 PR-C):** built as written above. `city_name` is the Arabic name. Search has
  its own limit of 30 per minute and user (`429` with `Retry-After`), next to the general one.
  The permission checked is `contract:read`. A body with unknown fields is refused (`422`).
  Results come from the newest extraction of each contract; archived contracts are never
  returned. A query of question words only returns an empty list.
- **Backend (P-15 PR-1):** every result carries `newer_version_pending` (boolean). It is `true`
  when the contract has a version above its current one (queued, failed, or without text).
  The passage always comes from the **current** version, which is not necessarily the one just
  below the newest (version 1 stays current while version 2 failed and version 3 is queued);
  a contract with no current version has no passages. The notice
  "توجد نسخة أحدث لم تُعالج بعد" is **not built in the frontend yet**: since the review of #20
  the search parser accepts the field and carries it as `newerVersionPending`, and nothing shows
  it; the detail parser ignores it. `GET /api/contracts/{id}` carries the same field, and its
  `page_count` is the current version's: 0 while no version is current, which includes a
  version that was processed but gave no searchable text.
