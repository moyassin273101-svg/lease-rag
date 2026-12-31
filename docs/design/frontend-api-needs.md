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
| POST | `/api/auth/login`, `/api/auth/password` | none (password) / session | Login form and change-password step (P-18 #37, P-22F): `{username, password}` → 200 `{must_change_password}` (an empty 200 is accepted too), one 401 for unknown user and wrong password, 429 when locked out; `{current_password, new_password}` → 204, 401 wrong current password (the session stays), 422 policy, 429. While `/me` says `must_change_password`, only the change step is shown (F-128 resolved). The development picker is shown only on a Vite development server |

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

### As built by the backend (P-15 PR-2) — §2 to §4

The routes exist now. Where they differ from the proposals above, the backend's shape holds
(the frontend follows the backend); the reasons are given.

| Proposal | As built | Why |
|---|---|---|
| `GET /api/admin/pending-contracts` | `GET /api/admin/pending` (`limit`, `cursor`). Each item also has `number_reading: {value, page, confidence}` or `null`. `suggestion.method` is the stored code (for example `label_anchor`) | Path and the extracted contract number with its page are an Architect decision (OPEN-23) |
| `POST /api/admin/contracts/{id}/city`, body `{city_id}` | `POST /api/admin/pending/{contract_id}/confirm`, body `{city_id, contract_number}`. `204` on success | City and number are confirmed in one transaction (OPEN-23). The number replaces the provisional `DOC-…` one; a number that starts with `DOC-` is a `422` |
| `404` or `409` for a concurrent confirmation | `404` (the contract no longer waits). `409` means only: the number is used by another contract. Its body names nothing | One documented behaviour; no leak of another contract |
| `GET /api/cities` | Built as proposed: active cities without the reserved one, `CityOut` | — |
| `GET /api/admin/cities` with `contract_count` | No `contract_count`. Each item has `is_active`. The reserved city is listed with `is_system: true` | A count would cross the caller's city scope |
| `POST /api/admin/cities/{id}/variants` | `PATCH /api/admin/cities/{city_id}`, body with any of `name`, `name_ar`, `is_active`, `add_variants` (a list). Returns the city. `POST /api/admin/cities` returns `201` with the city | One change route (P-15). Variants are only added; none is removed (OPEN-5) |
| `GET /api/admin/users` with `username` | No `username` (the table has none; the login subject is a credential). `roles` are display names | — |
| `POST`/`DELETE …/users/{id}/cities…` | `PATCH /api/admin/users/{user_id}`, body with `is_active` (needs `user:manage`) and/or `city_ids`, the full set after the change (needs `user:manage_cities`). Returns the user | One change route (P-15). Each field needs its own permission: `403` otherwise |

Common to all: unknown body fields and a body value of the wrong form (for example a `city_id`
that is not a UUID) are a `422`; a malformed ID in the path, and an unknown, reserved or
out-of-scope object in the path or the body, are one `404`; changing oneself is a `403`; `409` is a duplicate
(city code or name, spelling variant, contract number).

Also new:

- `GET /api/admin/needs-attention` (`contract:assign_city`): `{items: [{contract_id,
  contract_number, city, version, reason, since}], next_cursor}`. `reason` is a code
  (`no_searchable_text`, or the error class of the last attempt; `a1_page_image_too_large`
  is a page whose picture is over the size cap even at the lowest resolution).
- `GET /api/contracts` and `GET /api/contracts/{id}`: `status` is `active`, `expired`, `renewed` or
  `not_started` (derived, OPEN-24); `renewal_confirmed` is a boolean; `renewed_by` is
  `{contract_id, contract_number, starts_on}` or `null`. It is `null` for a contract whose renewing
  contract the caller cannot read, and it can be there while the contract is still `active` or
  `expired`. Query parameters `view` and `end_unknown`: [bulk-import-design.md](bulk-import-design.md) section 8.2.
- `GET /api/contracts/{id}/versions` (`contract:assign_city`): `{items: [{version, received_at,
  page_count, state}]}`, newest first; `state` is `current`, `previous` (label «نسخة سابقة»),
  `pending` or `needs_attention`.

### Contract terms — dates and rent confirmed by an administrator (P-21, backend built)

For the frontend agent. Permission for all of these: `contract:confirm_terms` (administrators).
Nothing here changes a shape the frontend already parses.

The terms object, used in every body and response below:

```json
{"start_date": "2024-03-01", "end_date": "2026-02-28", "annual_rent": 120000.5,
 "start_hijri": "1445-08-20", "end_hijri": null,
 "end_not_stated": false, "rent_not_stated": false}
```

- `start_date` is required. `end_date` and `annual_rent` are a value or `null`; `null` is
  accepted only with its mark (`end_not_stated` / `rent_not_stated`: «غير مذكور في العقد»), and a
  value only without it. Both marks are required booleans.
- Dates are `YYYY-MM-DD`; Hijri dates too (optional, `null` when the document has none).
  `annual_rent` is a number with at most two decimals, `0` or more.

Routes:

- `GET /api/admin/terms` (`limit`, `cursor`): `{items: [{id, contract_number, city, state}],
  next_cursor}`. Contracts with a confirmed number whose terms wait for an administrator.
  `state` is `unconfirmed` (never confirmed) or `needs_review` («يحتاج مراجعة»: a later
  processing read a value that differs from the confirmed one). No bulk action: one contract
  at a time.
- `GET /api/admin/contracts/{id}/terms`: `{contract_number, confirmed, confirmed_at,
  needs_review, readings, version}`. `version` is an opaque string (32 characters): the state
  shown (the current reading of the document and the last confirmation). Send it back
  unchanged with the confirmation; never build or change it. `confirmed` is the terms object or `null`. `readings` has the keys
  `start_date`, `end_date`, `annual_rent`, `start_hijri`, `end_hijri`, each `{value, page,
  confidence}` or `null`: what the current version's extraction read and the page to show
  beside it (the existing page panel, §6). `value` is text as read (dates `YYYY-MM-DD`, the
  rent digits only). Works for a waiting contract too, to prefill the first confirmation.
- `PUT /api/admin/contracts/{id}/terms`, body `{terms, reason, version}`: `204`. `version`
  is required. For a contract whose
  number is confirmed. `reason` (3 to 300 characters) is required when a confirmed value
  changes, optional otherwise (first confirmation, or keeping the values after a review).
- `POST /api/admin/pending/{id}/confirm` accepts `terms` and `terms_version` beside `city_id`,
  `contract_number` and `renews_contract_id`: city, number, link and terms are confirmed
  together or not at all. `terms_version` is the `version` of the `GET` above for this
  contract; the two fields go together (one without the other is a `422`). They are optional
  for now and become required once the frontend sends them.

Errors: `422` for a malformed body, terms that are not acceptable, or a change without a
reason (the body does not say which; the form knows the confirmed values); `404` for an
unknown, unreadable or malformed contract ID; `403` without the permission; `409` on `PUT`
for a contract that still waits for its city and number.

`409` also means a stale `version`, on `PUT` and on the confirmation with terms: since the
screen was loaded, another administrator confirmed the terms, or the document was read again.
Nothing was written. The screen loads `GET …/terms` again, shows the current values and
readings (and `needs_review`), and the administrator decides again. Do not retry with the old
body. The `409` body is the neutral one and does not say which of the causes it was.

Effect on what the frontend already shows: once the terms are confirmed, `effective_from` /
`effective_to` of `GET /api/contracts` are the confirmed values and `unconfirmed` is `[]`; an
end date confirmed as not stated is `null` with `unconfirmed: []`.

To ship together later (not built, needs the frontend parser change in the same release):
`unconfirmed` on chat `results` rows, and `needs_review` on the contracts list.

### Showroom name (P-22, backend built; migration 0034)

The file name of a contract's PDF suggests its showroom name. An administrator confirms or
corrects it with the terms; until then the suggestion is shown as unconfirmed.

- `GET /api/contracts` and `GET /api/contracts/{id}`: new key `showroom_name` (text or `null`).
  `unconfirmed` may now also contain `"showroom_name"`: the contract has no confirmed name,
  and the name shown is what the file name of the current version suggests. This is
  independent of the dates: after the terms are confirmed, a contract whose confirmation did
  not name the showroom still shows the suggestion with `"showroom_name"` in `unconfirmed`.
  Once an administrator set a name, that name is shown and is not in `unconfirmed`.
  **Built in the same PR on the frontend:** the contracts parser accepts the key and the new
  `unconfirmed` name, and the list and the contract page show the name with the existing mark.
- `GET /api/admin/contracts/{id}/terms`: new top-level key
  `showroom: {"name": text or null, "suggested": text or null}`. `name` is the contract's
  showroom name; `suggested` is what the current version's file name suggests. **The terms
  screen (#69) must accept this key** and offer one text field, prefilled with `name`, or with
  `suggested` when `name` is `null`.
- The terms object in `PUT …/terms` and in `terms` of `POST /api/admin/pending/{id}/confirm`
  takes one more, optional key `showroom_name`: text (1 to 120 characters) sets the name,
  `null` clears it, and a body without the key leaves the name as it is (so a client that does
  not know the key changes nothing). The server normalizes the text (NFC, single spaces, no
  tatweel) and answers `422` for a control or format character (line breaks, bidirectional
  marks, zero-width characters) or a path separator. A changed showroom name alone needs no
  `reason`. `confirmed` in the `GET` answer does not contain the key; read `showroom.name`.
- `needs_review` and the `needs_review` state of `GET /api/admin/terms` are also set when a
  new version of the document arrived after the confirmation under another file name. The
  confirmed name stays in effect; the screen shows `showroom.name` beside
  `showroom.suggested` and the administrator confirms again (keeping or changing the name).
- Chat: the tools take a `showroom` filter and the rows the model reads name the showroom.
  The `results` event is unchanged: no new key on rows, and `filters` never echoes the typed
  showroom text.
- Not built: no showroom on the pending list (`GET /api/admin/pending`); the terms `GET`
  works for a waiting contract and carries it. No list of showrooms and no autocomplete
  (OPEN-27 decision 1).

### Contracts access and upload (P-23) — exact contract, **built** (migrations 0036 and 0037)

**Built (part 1, `feat/p23-admin-contracts`, migration 0036):** the two permissions in `/me`;
the field code on `422`; `GET /api/admin/contracts`; `q` and `scope=upload_target` on
`GET /api/contracts`; `can_upload` on the user routes. **Built (part 2, branch
`feat/p23-uploads`, migration 0037, [p23-uploads-design.md](p23-uploads-design.md)):**
`POST /api/uploads`, `GET /api/uploads`, `GET /api/uploads/{id}`, everything about a file,
and "Deciding an upload" below. **The contract of part 2 is final as written here; build
against it.** One thing is not verified: the real ClamAV scan is postponed (F-140), so
development runs with the scan off and no real contract is uploaded before that scan has
passed. The routes and their answers do not change when it is turned on.

As built, where the text below leaves a choice:

- A `422` that a rule over several values causes names the field the screen should mark:
  an end date before the start date, or an end date together with its "not stated" mark, is
  `end_date`; a rent together with its mark is `annual_rent`; a start year out of range is
  `start_date`. `terms_version` of the confirmation is reported as `version`.
- A `422` that the database function gives (today only a changed value without a reason) has
  `error.details` with one item, `{"field": ...}`, without `loc` and `type`.
- `GET /api/contracts` keeps ignoring a query parameter it does not know, as before; only
  `GET /api/admin/contracts` refuses one with `422`.
- A user whose only role is `contract_uploader` holds no `contract:read`, so
  `GET /api/contracts` answers `403` for them, with or without `scope`. An uploader is
  expected to be a reader of their cities as well.
- `can_upload` in the user list says whether the user holds the `contract_uploader` role. An
  administrator may upload through the `administrator` role and still shows `false`.
- Taking the right away (`can_upload: false`) needs `user:manage` only; giving it also needs
  the actor to hold `contract:upload`.

For the frontend agent: build against this; the backend builds the same. Decided by the
Architect, 2026-12-24. Design: `docs/design/p22-p24-plan.md`, part P-23. Everything under
"Common to all" above holds (one `404` for an unknown, unreadable or malformed object; `422`
for unknown fields and malformed values; the error body `{"error": {code, message,
request_id}}`). Every `POST` and `PATCH` needs the session and a trusted `Origin` header, as
every state-changing request today (`403` otherwise). No endpoint returns "action" codes: the
screen derives the actions from the state and from `/me` permissions, and the server enforces.

**Permissions in `/me`.** Two new codes may appear in `permissions`: `contract:read_details`
(the admin contracts table) and `contract:upload` (the upload screen).

**Where a user may upload (OPEN-31, decided).** Two cases, told apart by `/me` permissions:

- `contract:upload` **and** `contract:assign_city` (administrators; the `administrator` role
  holds both): any active city that is not the reserved one. The city list for the form is
  `GET /api/cities` (it exists: active cities without the reserved one, `{id, code, name,
  name_ar}`; this caller may read it because of `contract:assign_city`).
- `contract:upload` without `contract:assign_city` (uploaders): exactly `cities` of `/me`.
  With no city the user can upload nothing. They do not call `GET /api/cities`.

`contract:read_all` alone never widens an upload, in either case.

#### Terms: field code on `422`, and `showroom`

- `PUT /api/admin/contracts/{id}/terms` and `POST /api/admin/pending/{id}/confirm`: every item
  of `error.details` of a `422` carries `field`, one of a closed list: `start_date`,
  `end_date`, `annual_rent`, `start_hijri`, `end_hijri`, `end_not_stated`, `rent_not_stated`,
  `showroom_name`, `reason`, `version`, `city_id`, `contract_number`, `renews_contract_id`,
  `terms` (the object as a whole, or a field the list does not name). `reason` is the code for
  a changed value without a reason. The input is never repeated. Items of a body the server
  refused while parsing keep `loc` and `type` beside `field`; read `field` only.
- `GET /api/admin/contracts/{id}/terms` always returns `showroom` with both keys, `name` and
  `suggested`, each text or `null` (as built in P-22).

#### `GET /api/admin/contracts` — the full table

Permission `contract:read_details`; `403` without it (a collection). The rows are the
contracts the caller can read under RLS, the waiting ones included for those who can read them.

Query (all optional; an unknown parameter or value is a `422`):

| Parameter | Value |
|---|---|
| `limit` | 1 to 100, default 20 |
| `cursor` | `next_cursor` of the previous page, unchanged. Valid only with the same `sort` and filters: otherwise `422` |
| `city_id` | UUID of one city. A city that does not exist or holds nothing the caller reads gives an empty list, not a `404` |
| `status` | `active`, `expired`, `renewed` or `not_started` |
| `view` | `current` (active), `upcoming` (not started) or `archive` (expired and renewed) |
| `end_unknown` | `true`: only contracts without a known end date, except those confirmed as "end not stated" |
| `confirmation` | `pending`, `terms_unconfirmed`, `needs_review` or `confirmed` (see the field below) |
| `q` | 1 to 80 characters after trimming. Matches when the contract number or the showroom name shown contains it; Arabic letter forms, diacritics, tatweel and case are folded on both sides; `%` and `_` are plain characters; a text that folds to nothing matches nothing. Never repeated in a response |
| `sort` | `contract_number` (default), `effective_to`, `annual_rent`, `created_at`; a leading `-` for descending (`-created_at`). Empty values come last in both directions; ties follow the contract ID |

Response `200`: `{"items": [...], "next_cursor": text or null, "total": integer}`. `total`
counts the contracts that match the filters and that the caller can read, on every page.

| Key of an item | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `contract_number` | text | Provisional (`DOC-…`) while `confirmation` is `pending` |
| `showroom_name` | text or `null` | As on `GET /api/contracts` |
| `unconfirmed` | list | As on `GET /api/contracts`: `effective_from`, `effective_to`, `showroom_name` |
| `city` | `{id, code, name, name_ar}` or `null` | `null` while the contract waits for its city |
| `status` | `active` / `expired` / `renewed` / `not_started` | Derived ([bulk-import-design.md](bulk-import-design.md) section 8.2) |
| `renewal_confirmed` | boolean | A confirmed renewal exists, also one the caller cannot read |
| `renewed_by` | `{contract_id, contract_number, starts_on}` or `null` | `starts_on`: its confirmed start, or `null` |
| `effective_from`, `effective_to` | date or `null` | |
| `start_hijri`, `end_hijri` | `YYYY-MM-DD` text or `null` | Confirmed values only |
| `annual_rent` | number or `null` | Confirmed value only; `null` until the terms are confirmed |
| `end_not_stated`, `rent_not_stated` | boolean | The marks of P-21 |
| `lessee_name`, `unit_number` | text or `null` | As read from the current version. No person confirmed them: show them as read, not as confirmed data |
| `confirmation` | one code | `pending`: waits for city and number. `terms_unconfirmed`: number confirmed, terms never confirmed. `needs_review`: terms confirmed and a later reading or file name differs. `confirmed`: terms confirmed, nothing to review |
| `number_confirmed_at`, `terms_confirmed_at` | date-time or `null` | |
| `number_confirmed_by`, `terms_confirmed_by` | `{id, display_name}` or `null` | |
| `version` | integer | The current document version; 0 while none is processed |
| `version_count` | integer | |
| `newer_version_pending` | boolean | As on the contract page |
| `page_count` | integer | Pages of the current version; 0 while none |
| `archived` | boolean | |
| `created_at` | date-time | When the contract was first registered |

Actions the screen may offer, each still checked by its own route: confirm city and number
(`confirmation` is `pending`, needs `contract:assign_city` and `contract:confirm_terms`);
confirm or correct the terms (not `pending`, `contract:confirm_terms`); versions
(`contract:assign_city`); open the contract page (`city` is not `null`).

#### `GET /api/contracts` — the reader list

The item has these keys: `id`, `contract_number`, `showroom_name`, `city`, `status`,
`renewal_confirmed` (added with the views, 2026-12-31), `renewed_by`, `effective_from`,
`effective_to`, `unconfirmed`, `archived`. No rent, no parties, no `needs_review`. This is the final reader
list. The contract page and the chat keep what they show today, the rent included: leaving the
rent out of the list is simplification, not secrecy.

Two new optional query parameters:

- `q`: as in the table above (contract number or showroom name).
- `scope=upload_target`: the target picker of a new version or a renewal. Needs
  `contract:upload` (`403` without it). Only contracts whose number is confirmed and that
  are not archived. For a caller who also holds `contract:assign_city`: every such contract
  the caller can read. For every other uploader: only those in the caller's own cities
  (`cities` of `/me`), also for a holder of `contract:read_all`. Use it with `q`. Any other
  value of `scope` is a `422`.
  **For a `renewal`, do not offer a contract whose `status` is `renewed`** (OPEN-33, decided
  2026-12-28): the API accepts such an upload, but the administrator's confirmation with that
  link is refused (`409`), because a contract is renewed once. It stays a valid target for a
  new `version`.

#### `POST /api/uploads`

Permission `contract:upload`; `403` without it. `multipart/form-data`, one file per request:

| Part | Value |
|---|---|
| `file` | The PDF. Declared type `application/pdf`; 1 byte to 20 MB. Its file name is used only to suggest the showroom name |
| `kind` | `new`, `version` or `renewal` |
| `city_id` | For `new`: required, a city the caller may upload into (see "Where a user may upload"). For `version` and `renewal`: must be left out (the target's city is used) |
| `contract_id` | For `version` and `renewal`: required, the target (from the picker above). For `new`: must be left out |

| Answer | When | Body |
|---|---|---|
| `202` | Accepted: stored for checking, one job queued | The upload item (below), `state` `queued` |
| `200` | The caller already uploaded this same file for the same kind and target, and that earlier upload still counts (below) | That earlier upload item, in the state it is in. Nothing new is stored |
| `422` | A part is missing, of the wrong form, empty, or does not fit the `kind` | `validation_error`, `details` with `field`: `file`, `kind`, `city_id` or `contract_id` |
| `413` | The file is larger than 20 MB (the server stops reading there) | `error.code` `too_large` |
| `415` | The declared type is not `application/pdf`, or the file does not begin as a PDF | `error.code` `not_a_pdf` |
| `429` | A limit: the user's daily uploads (30), the space for unchecked files, or the length of the queue. Header `Retry-After` (seconds). Nothing is stored. The body does not say which limit | `error.code` `upload_limit` |
| `404` | The city is not one the caller may upload into, is the reserved one, or is not active; or the target does not exist, cannot be read by the caller, is outside the cities the caller may upload into, is not confirmed, or is archived | `error.code` `not_found`, the same body for every case |

**When the caller's earlier upload counts** (the `200`): while it is not rejected; while it
is rejected with `try_again_later`; and for 7 days after a rejection for the file itself
(`not_a_pdf`, `encrypted`, `too_many_pages`, `too_large`, `damaged`, `malware`,
`no_readable_text`, `page_image_too_large`), so the user sees at once why the same file
fails. It **never** counts when it was rejected with `upload_again`, `rejected_by_admin` or
`duplicate`: the same file is then accepted as a new upload (`202`).

A file that already exists in any other way (another user's upload that is not rejected, a
document of a contract that an administrator did not reject, archived contracts included, or
the caller's upload for another kind or target) is accepted like any upload (`202`) and its
upload then becomes `rejected` with `reason_code` `duplicate`. Nothing names the contract or
the user that has it. A file whose upload an administrator rejected may be uploaded again, by
anyone.

Two more refusals of `POST /api/uploads`: `429` `upload_limit` also when too many uploads
are being received at once (4 in all, 2 a user; `Retry-After: 5`) or the server is short of
disk space (`Retry-After: 3600`); every other limit answers `Retry-After: 60`. `408`, `error.code` `upload_timeout`, when the file did not arrive
within 60 seconds (nothing stored; the user may try again).

#### `GET /api/uploads` and `GET /api/uploads/{id}`

Permission `contract:upload`; `403` without it on the list. Only the caller's own uploads,
whatever else the caller may read; `GET /api/uploads/{id}` answers `404` for an upload of
someone else, an unknown ID and a malformed ID alike.

List: `limit` (1 to 100, default 20) and `cursor`; newest first. Response
`{"items": [...], "next_cursor": text or null}`, with the header `Retry-After: <seconds>` on
every list response: the pause before the next poll (5 while an item of the page is `queued`
or `processing`, else 30). Follow it when it is longer than the
frontend's own backoff (2 s, 4 s, 8 s … 30 s; poll only while an item shown is `queued` or
`processing`, never per file).

| Key of an upload item | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `kind` | `new` / `version` / `renewal` | |
| `city` | `{id, code, name, name_ar}` | The city named at upload, or the target's city. A suggestion until an administrator confirms |
| `state` | one code | `queued` «في الانتظار», `processing` «قيد المعالجة», `awaiting_confirmation` «بانتظار التأكيد», `confirmed` «مؤكد», `rejected` «مرفوض» |
| `reason_code` | one code or `null` | Set only when `state` is `rejected` |
| `showroom_suggested` | text or `null` | What the file name suggests |
| `created_at` | date-time | |
| `target_contract_number` | text or `null` | For `version` and `renewal`, and only while the caller can read the target; otherwise `null` |
| `contract_id` | UUID or `null` | Only after an administrator confirmed, and only while the caller can read the contract (a link to the contract page); otherwise `null` |

`reason_code`, the final closed list of **twelve** codes. An unknown code must show a
generic text, not the code.

| Code | Meaning for the uploader |
|---|---|
| `not_a_pdf` | The file is not a PDF |
| `encrypted` | The PDF is protected by a password |
| `too_many_pages` | More than 100 pages |
| `too_large` | Larger than the limit |
| `damaged` | The file cannot be read |
| `malware` | The scan found a threat. Nothing else is told |
| `no_readable_text` | No text could be read from it |
| `page_image_too_large` | **New.** A page picture is too large: scan again at a lower resolution or a smaller page size. The same file will fail again |
| `duplicate` | The file is already in the system |
| `rejected_by_admin` | An administrator rejected it. The administrator's reason and name are never shown. The same file may be uploaded again |
| `try_again_later` | Not the file's fault, and the file is still held: do **not** ask the user to upload it again; an administrator runs it again and the state returns to `processing` |
| `upload_again` | **New.** Not the file's fault, and the file is no longer held: ask the user to upload it again. It does not count against the daily limit |

`state` of a `version` upload: `awaiting_confirmation` until an administrator accepts it
(`confirmed`) or rejects it. For `new` and `renewal` it follows the contract's confirmation.

#### Deciding an upload (administrator) — `GET /api/admin/uploads`, accept, reject

Final (Architect, 2026-12-28). Permission for every route here: `contract:assign_city`, the
permission of the confirmation queue; `403` without it (audited). The common rules hold: one
`404` for an unknown or malformed ID and for an upload whose target the caller cannot read;
`422` for an unknown query parameter or body field and a malformed value; `POST` needs a
trusted `Origin`. Nothing an upload brings is visible to readers before the decision. An
administrator may decide their own upload.

**`GET /api/admin/uploads`** — query (all optional): `state` = `awaiting_confirmation`
(default; oldest first) or `all` (newest first); `limit` 1 to 100, default 20; `cursor`
(valid only with the same `state`, else `422`). Response `{"items": [...], "next_cursor":
text or null}`.

**`GET /api/admin/uploads/{id}`** — one item, with three more keys (`readings`,
`confirmed`, `showroom`). Fetch it when the administrator opens an upload, not for every
row. What is audited as a read (`contract.read`, with the upload's ID): the readings of a
loaded `version`, and every page picture served by the image route below. Opening a `new` or
a `renewal`, or a version that is not loaded yet, shows no contract content and writes no
audit row.

| Key of an item | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `kind` | `new` / `version` / `renewal` | What the uploader proposed |
| `state` | one code | The five states of the uploader's item |
| `reason_code` | one code or `null` | When `rejected`; the list above |
| `created_at` | date-time | |
| `uploader` | `{id, display_name}` | Who uploaded |
| `city` | `{id, code, name, name_ar}` | The suggested city (`new`), or the target's city |
| `showroom_suggested` | text or `null` | What the file name suggests |
| `target` | `{contract_id, contract_number, city}` or `null` | For `version` and `renewal`: the contract the uploader chose. `city` as above |
| `contract_id` | UUID or `null` | The contract that holds the uploaded document, once it is loaded: the waiting contract for `new` and `renewal` (the ID of the existing confirmation routes and of `GET /api/admin/contracts/{id}/terms`), the target for `version`. `null` until then |
| `document` | `{version, page_count, has_page_images}` or `null` | The loaded document; `null` until it is loaded. `has_page_images`: every page has its picture |
| `current_version` | integer or `null` | `version` only: the version of the target that is current now (0 while none); `null` for the other kinds |
| `decision` | `{by: {id, display_name}, at, reason}` or `null` | After an accept (`reason` is `null`) or a reject (`reason` is the code sent) |
| `readings` | object or `null` | **Single item only; `version` only; once loaded.** What the uploaded version reads, exactly as `readings` of `GET /api/admin/contracts/{id}/terms`: keys `start_date`, `end_date`, `annual_rent`, `start_hijri`, `end_hijri`, each `{value, page, confidence}` or `null`. `page` is a page of the **uploaded** document: show it with the image route below, not with the contract's |
| `confirmed` | the terms object or `null` | **Single item only; `version` only.** The target's confirmed terms (as `confirmed` of the terms route), to show beside the readings |
| `showroom` | `{name, suggested}` or `null` | **Single item only; `version` only.** `name`: the target's showroom name; `suggested`: the uploaded file's suggestion |

No file name, no hash, no job details. In the list the three last keys are absent.

**`GET /api/admin/uploads/{id}/pages/{n}/image`** — the picture of page `n` (1 to
`document.page_count`) of **the uploaded document**, current or not. `200` `image/png`,
`Cache-Control: private, no-store`; the rules of the contract's image route hold (fetch a
page when it is shown; object URL; nothing stored; each picture served is audited as a read).
One `404` for an unknown or malformed upload or page, a target the caller cannot read, a
document that is not loaded yet, and a picture that is not stored. For a `version` this is
the only way to see the waiting document: `GET /api/contracts/{id}/pages/{n}/image` keeps
serving the current version.

**What the screen does, by kind:**

- `new`, `renewal`: confirm with the **existing** route
  `POST /api/admin/pending/{contract_id}/confirm`, body unchanged, using the item's
  `contract_id`. Prefill the city from `city` and, for a `renewal`, `renews_contract_id`
  from `target.contract_id`; the administrator may change both. The upload becomes
  `confirmed` when the contract is. `accept` on these kinds is a `404`.
- `version`: show `readings` beside `confirmed`, with the pages, then
  **`POST /api/admin/uploads/{id}/accept`**, body `{"current_version": n}` with the
  `current_version` of the item as shown. `204`: the uploaded version is now the current
  one. If its readings differ from the confirmed terms the contract shows `needs_review`
  by the existing rule.
- Any kind: **`POST /api/admin/uploads/{id}/reject`**, body `{"reason": code}`, one of
  `wrong_document`, `wrong_target`, `wrong_kind`, `unreadable`, `superseded`, `other`.
  `204`. The uploader sees `rejected`, `rejected_by_admin`, nothing more. A wrong target or
  a wrong kind cannot be edited: reject, then upload the file again with the right choice
  (it is accepted: a rejected file is no duplicate).

| Answer of accept and reject | When | `error.code` |
|---|---|---|
| `204` | Done | |
| `403` | No `contract:assign_city` | `forbidden` |
| `404` | Unknown or malformed ID; a target the caller cannot read; accept on a `new` or `renewal` | `not_found` |
| `409` | The upload does not wait for a decision (not loaded yet, already decided or confirmed); `current_version` is no longer the current one; or (accept) the uploaded version is not higher than the current one. Load the item again and decide again; never retry with the old body | `conflict` |
| `409` | Accept only: a page of the uploaded document has no picture (`document.has_page_images` is `false`). Do not retry; the pages are not ready | `no_page_images` |
| `422` | Unknown body field, an unknown reason, a `current_version` that is not a whole number of 0 or more | `validation_error` |

**Two waiting versions of one contract.** Both are listed. After the higher one is accepted,
the lower one still waits but can no longer be accepted (`409`): its `document.version` is
not above `current_version`. Offer only reject for it (`superseded`).

**Effects on shapes the frontend already parses:**

- `newer_version_pending` (contract page, search result, admin table) is `true` while a
  version with a higher number than the current one exists **and was not rejected**. A
  version that waits for a decision raises it; a rejected one never does.
- `GET /api/contracts/{id}/versions`: `state` gains two values, `awaiting_decision` (an
  uploaded version that waits) and `rejected` (an administrator rejected it). The parser
  must accept them before uploads are used.

#### Granting upload: `PATCH /api/admin/users/{id}`

The body accepts one more optional key, `can_upload` (boolean), beside `is_active` and
`city_ids`. It needs `user:manage`. `true` gives the user the `contract_uploader` role, `false`
takes it away; both write an audit row. The existing rule holds: an actor cannot give a
permission the actor does not hold (`403`), and cannot change their own account (`403`). Each
item of `GET /api/admin/users`, and the `PATCH` answer, gains `can_upload` (boolean).
Decided (OPEN-31): the `administrator` role holds `contract:upload`, so an administrator can
grant it; the rule has no exemption.

### Used by the frontend (P-23)

Built against the contract above while the backend is not built (`feat/frontend-p23-contracts-upload`);
checked with stubbed answers only. Notes for the backend and the Architect:

- **Admin table** (`/admin/contracts`, tab «كل العقود», last tab, shown with
  `contract:read_details`): sends only the filters that are set and leaves the default sort
  out (`limit=20` alone for the first page). Filters and order are applied with a button, not
  per keystroke. The city filter is shown only to a caller who may read `GET /api/cities`
  (`contract:assign_city` or `user:manage_cities`); it lists active cities only, so contracts
  of an inactive city cannot be filtered by city. A row that breaks the documented shape
  makes the whole answer an error. Actions are links: `pending` → `/admin/pending`, any other
  state → `/admin/terms?contract=<id>`; the contract number links to the contract page when
  `city` is not `null`.
- **Reader list**: a search field sends `q` (trimmed, at most 80 characters); an empty search
  sends no `q`. The page's own address never carries the text.
- **Upload** (`/uploads`, menu item «رفع العقود», shown with `contract:upload`): the parts
  are exactly `file`, `kind` and `city_id` or `contract_id`. The file part is always declared
  `application/pdf` (some systems give a PDF no type); before sending, the client refuses an
  empty file, one over 20 MB and one that does not begin with `%PDF-` (a convenience: the
  server is the control). The target picker calls `GET /api/contracts?scope=upload_target&q=…`
  only after a search with text. A user with no city is offered `version` and `renewal` only.
- **Upload list**: one list request for everything shown (`limit` = the number shown, 20 to
  100), never per file; polled only while an item is `queued` or `processing`: 2 s, 4 s, 8 s …
  30 s, from 2 s again when a state changes, not while the tab is hidden, and never sooner
  than `Retry-After` (read as whole seconds from 1 to 3600; anything else is ignored). A
  failed poll shows nothing and the next one waits longer; a `403` removes the list and the
  form. `GET /api/uploads/{id}` is not used. An unknown `state` or `reason_code` shows a
  generic text, never the code.
- **Upload grant**: the users screen shows `can_upload` and sends `{can_upload: true|false}`
  alone; taking it away has a confirmation step. When the server does not send `can_upload`
  (before P-23) no switch is offered.
- **Administrator and `can_upload`**: `can_upload` reports the uploader role only, so an
  administrator without that role answers `false` although the administrator role lets them
  upload. For a user whose `roles` hold `administrator` and whose `can_upload` is `false` the
  screen shows «الرفع ضمن دور مسؤول النظام» in place of «لا» and offers no grant. The role
  name is read for this text only; it decides no access.
- **Since backend part 2** (#88): `GET /api/uploads` exists and nothing is stubbed in the
  end-to-end scenarios. The upload screen still treats a `404` of the list like a `403` (no
  form, no list).
- **A higher general limit for the test stack** (done, 2026-12-28): the e2e suite sends more
  than 120 requests a minute as the seed administrator, so `rate_limit_api_per_minute`
  answered `429` in the middle of a scenario. `compose.yaml` now passes
  `LEASE_RATE_LIMIT_API_PER_MINUTE` to the `api` service (default 120, unchanged), and only the
  e2e job of CI sets it to 1000; a local test stack is started the same way
  ([frontend/e2e/README.md](../../frontend/e2e/README.md), "P-23"). Nothing about production
  changes.
- **Field codes of a `422` on the two terms routes**: `api/client.ts` keeps only the `field`
  of each item of `error.details` (a short lowercase code; `loc`, `type`, the message and any
  input are dropped unread). Each code shows the frontend's own message beside its field:
  `start_date`, `end_date`, `annual_rent`, `start_hijri`, `end_hijri`, `showroom_name` and
  `reason` beside their inputs; `end_not_stated` beside the end date and `rent_not_stated`
  beside the rent; on the city queue also `city_id`, `contract_number` and
  `renews_contract_id`. `version`, `terms`, a code outside the list, a code whose field the
  form does not show, or a `422` with no code keep the general message, so nothing is refused
  silently. The input is never repeated.
- **`q` and addresses**: `q` travels only in the query string of the two list requests (the
  accepted exception in `AGENTS.md`). The address of the page never carries it; the stubbed
  browser scenarios check that.
- **Page picture**: after a failed or limited load the panel offers «إعادة المحاولة», which
  asks for the same page once per press. A `404` («لا توجد صورة لهذه الصفحة») offers none.

### Deciding an upload — used by the frontend (P-23, `feat/frontend-p23-upload-decisions`)

Built against the final contract "Deciding an upload"; checked with stubbed answers (Vitest,
and Playwright with axe and keyboard) and, since #88, end to end against the real API and the
real ingestion services (`frontend/e2e/uploads.spec.ts`, scan off, synthetic files). Notes for
the backend and the Architect:

- **Screen** `/admin/uploads` (tab «الملفات المرفوعة», after the confirmation queue, shown with
  `contract:assign_city`). `GET /api/admin/uploads?limit=20`; `state=all` is sent only for the
  second choice of the filter, and a cursor only with the state it came with. A `403` or `404`
  on the list shows «لا تملك صلاحية القرار في الملفات المرفوعة».
- **The single item** (`GET /api/admin/uploads/{id}`, audited) is asked for when a `version`
  is opened, and once more after a `409` or by «إعادة التحميل»; and once by the confirmation
  opened from a `new` or `renewal` (below). On the uploads screen a `new` or `renewal` is shown
  from the list item.
- **Pages of the uploaded document** are shown for every kind, so nothing is rejected unseen:
  `GET /api/admin/uploads/{id}/pages/{n}/image`, one request for the page shown and none for
  the others (each is audited). With `has_page_images` false the screen says the pictures are
  not ready and asks for none.
- **A version**: its readings beside `confirmed` and `showroom`, a mark on each value that
  differs (the rent compared as a number), and the pages from
  `GET /api/admin/uploads/{id}/pages/{n}/image` only — the contract's own image route is never
  used on this screen. Accept sends exactly `{"current_version": n}` with the value of the item
  as shown. Accept is offered only when `document.version` is above `current_version` and
  `has_page_images` is true; otherwise the screen says why and offers reject only (with
  `superseded` preselected for a lower version).
- **Reject** (any kind): a reason of the closed list, then a confirmation step; the body is
  exactly `{"reason": code}`. Nothing is sent before the step is confirmed.
- **`409`**: on `conflict` the item is loaded again and the administrator decides again;
  nothing is resent. On `no_page_images` the screen shows its own text, reloads nothing and
  resends nothing. A `404` on a decision says the upload is no longer there and lists again.
- **`new` and `renewal`** link to `/admin/pending?upload=<id>`: the upload's ID and nothing
  else. The confirmation reads `GET /api/admin/uploads/{id}` once and takes the waiting
  contract (`contract_id`), the city (`city`) and, for a renewal, the target (`target`) from
  the answer, so an address cannot claim what an uploader chose. It shows that contract first,
  with the city and the renewed contract filled and still changeable, the target's contract
  NUMBER beside the field, and a note that says so. A city outside `GET /api/cities` is not
  filled. A `404`, an ID that is not a UUID, or an upload that is not `awaiting_confirmation`
  (or is a `version`, or has no `contract_id`) shows a plain message and fills nothing. After
  the confirmation the address no longer names the upload. A contract that is not among the
  first 20 waiting ones gets a notice that points to «عرض المزيد» (accepted for now).
- **Target picker of the upload form**: for a `renewal`, a contract whose `status` is `renewed`
  is shown with «مجدد من قبل» and cannot be chosen; for a `version` it can. Switching the kind
  from version to renewal clears such a target. Display only: the server still decides.
- **Upload screen**: `408` has its own text («لم يصل الملف كاملًا… حاول مرة أخرى»);
  `page_image_too_large` and `upload_again` have their own texts; `rejected_by_admin` now says
  the file may be uploaded again. `Retry-After` needed no change (whole seconds from 1 to 3600).
- **Versions list**: `awaiting_decision` («مرفوعة، بانتظار قرار مسؤول النظام») and `rejected`
  («رفضها مسؤول النظام») are accepted and shown.

### Used by the frontend (P-19F)

The admin screens call these routes through `src/api/admin.ts`; the typed mock is used only by a
development server started with `VITE_ADMIN_MOCK=1` and never reaches the production bundle.

- Bodies hold exactly the API fields: confirm `{city_id, contract_number}`; new city `{code,
  name, name_ar}`; city change only the changed fields of `name`, `name_ar`, `is_active`,
  `add_variants`; user change `{is_active}` or `{city_ids}` (the full set).
- Status mapping: `401` ends the session; `403` and `404` give one neutral message; `409` a
  neutral text per screen (contract number used, duplicate city or variant, last user manager);
  `422` a field message that never repeats the input; `429` a wait message.
- The confirmation form has an optional «يجدد عقد رقم» field (#26): a contract ID, sent as
  `renews_contract_id` only when filled and well formed. A `404` (unknown, unreadable or malformed
  ID) and a `409` give neutral messages (F-122).
- `GET /api/cities` needs `contract:assign_city` or `city:manage`. A holder of only
  `user:manage_cities` cannot list the cities to grant; the screen then offers only removal of
  the user's present cities (F-121). Decided 2026-12-20: the backend opens the active city list
  (id + name) to `user:manage_cities` in P-17 (PR #30); since P-21F the users screen reads it and
  the removal-only fallback is gone (a refused list is a failed load).
- A `needs-attention` reason other than `no_searchable_text` is shown as its code only when it is
  a plain identifier; anything else shows a generic text.
- Contract detail: `status` and `renewed_by` as above (a link only when `renewed_by` is given);
  the version list is fetched only when `/me` holds `contract:assign_city`, and is hidden on a
  `403` or `404`.

### Admin users screen (feat/admin-users-screen)

Uses only `GET /api/admin/users`, `PATCH /api/admin/users/{id}` and `POST
/api/admin/users/{id}/password` (P-18, `user:manage`).

- Deactivation asks first and says every session of the user ends now (`authz.update_user`
  deletes them); reactivation needs no step. `403` (no permission, or one's own account), `409`
  (last user manager) and `404` each give a clear neutral text.
- Temporary password: the admin types the login name (trimmed, lower case, `^[a-z0-9_.-]{3,64}$`,
  checked before sending); body `{login_name}`. The answer must be exactly `{login_name,
  temporary_password}`; the password is shown once in a dialog with a copy button and a warning to
  deliver it privately. It is never stored, logged or put in an address; closing the dialog drops
  it. `409` login name taken, `403`, `404`, `422` each have a text. The user changes it at first
  login (P-18 flow). Hidden without `user:manage`.
- Search filters the loaded list by display name or role, in the browser.

Missing (not built, backend to decide):

| Need | Why |
|---|---|
| `login_name` (nullable) in each `GET /api/admin/users` item | The list cannot show the login name or search by it; the admin must type it when setting a password, and cannot see whether a user already has one |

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

### As built by the backend (P-17, PR #30) and used by the frontend (P-21F)

- `POST /api/chat`, permission `contract:read` or `contract:read_all` (F-69). Body
  `{"messages": [{"role": "user"|"assistant", "content": "…"}]}`: 1–10 turns, the last from the
  user, each 1–2,000 characters, together ≤ 8,000; extra fields → `422`. The frontend trims the
  history to fit (oldest first) and sends only questions with a complete answer as history.
- Answer: `text/event-stream`, events `delta` `{"text"}`, `citations`
  `[{"contract_id", "contract_number", "city_name", "page", "snippet"}]`, `done`
  `{"request_id"}`, `error` `{"code", "message", "request_id"}`. Before the stream: `401`, `422`,
  `429` (rate, in-flight limit of 2, daily token budget), `503` (no model configured).
- Frontend (`src/api/chat.ts`): fetch + ReadableStream (EventSource cannot POST); every event is
  checked field by field, unknown events are ignored, a malformed event fails the whole answer
  and nothing of it is shown; the model text is rendered as text only. `error` and a broken
  stream keep the text so far, marked incomplete; the `error` code and message are never shown.
  `401` → login; `403`, `422` («السؤال طويل جدًا»), `429`, `503` («المساعد غير متاح حالياً») →
  neutral messages, no automatic retry. Stop aborts the request; at most two answers in flight.
- The citation chip opens a panel with the `snippet`, city and page and a link to the contract;
  §6 below is not built, so the full page is not shown (F-125).

### As built by the backend (P-17, final) — exact contract

Source of truth: `src/lease_rag/api/chat.py`, `src/lease_rag/chat/grounding.py`. Defaults are the
development values of `src/lease_rag/config.py`; a deployment may change them.

**Request.** `POST /api/chat`, session cookie, a trusted `Origin` (CSRF check), JSON body only:

```json
{"messages": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"},
              {"role": "user", "content": "…"}]}
```

1–10 turns; `role` is `user` or `assistant`; the last turn is the user's; each `content` is 1–2,000
characters after trimming; all together at most 8,000; any other field → `422`. Nothing of the
conversation is stored: the client sends the recent turns every time. The server keeps only the
last 4 earlier turns for the model (`LEASE_CHAT_HISTORY_TURNS`). A short follow-up (fewer than 3
search terms) is searched together with the user's previous question.

**Refusals before the stream** (JSON, `{"error": {"code", "message", "request_id"}}`; no body
text is ever echoed back):

| Status | `code` | When |
|---|---|---|
| `401` | `unauthorized` | no valid session |
| `403` | `forbidden` | no trusted `Origin`, or neither `contract:read` nor `contract:read_all` |
| `422` | `validation_error` | the body breaks a rule above; `details` holds location and type only |
| `429` | `too_many_requests` | 10 requests per minute per user; 2 answers in flight per user; daily token budget (200,000 per user). `Retry-After` in seconds (the budget says 3,600). The refusal is audited |
| `503` | `service_unavailable` | no chat model configured (`LEASE_LLM_PROVIDER=none`) |

**Stream.** `200`, `Content-Type: text/event-stream`, `Cache-Control: no-store`. Each event is
`event: <name>\ndata: <one line of JSON>\n\n` (UTF-8, Arabic not escaped, newlines in text
escaped by JSON, so a data line never ends an event early). Events, in this order:

| Event | Data | Notes |
|---|---|---|
| `delta` | `{"text": "…"}` | zero or more; whole sentences, each with at least one valid citation `[n]` |
| `citations` | `[{"contract_id", "contract_number", "city_name", "page", "snippet", "status"}]` (`status` since 2026-12-31: the four values of the contract list, never `null`) | once; only the passages the answer cites, in the order first cited; `[]` with the "no information" sentence |
| `done` | `{"request_id": "…"}` | the answer is complete |
| `error` | `{"code": "timeout" \| "model_unavailable", "message", "request_id"}` | instead of `citations` and `done`; the stream ends; the text so far is incomplete |

- `[n]` in the text is the number of a passage given to the model. The `citations` entries carry
  no number: they are listed in the order in which each `[n]` first appears in the text, so the
  k-th distinct `[n]` of the text is the k-th entry. Numbers outside the retrieved passages are
  removed from the text before it is sent.
- A sentence without a valid citation is not sent. When no sentence survives, or no passage the
  caller may read matches, the whole answer is exactly
  `لا توجد معلومات كافية في العقود المتاحة لك.` followed by `citations: []` and `done` (no
  model call in the second case).
- The answer is capped at 600 tokens (`LEASE_LLM_MAX_TOKENS`) and 60 seconds; after that the
  stream ends with `error` `timeout`.
- Closing the connection stops the generation; the in-flight slot is released and the tokens
  used so far are counted.

### Agentic chat (P-19 PR-B) — additions to the contract above

When the configured model supports tool calling, the model chooses tools (passage search, list,
count, rent aggregate, contract fields). The stream keeps every event above and adds:

| Event | Data | Notes |
|---|---|---|
| `results` | `{"tool": "list_contracts" \| "count_contracts" \| "aggregate_rent", "rows": [...], "summary"?: {...}, "filters": {...}}` (`filters`: F-135, below) | zero or more, one per list/count/aggregate tool call, sent as soon as the call has committed; it may follow `delta`s of an earlier round (the model may write a cited sentence, then call a tool), so the client inserts it where it arrives and does not assume it precedes all answer text |
| `done` | `{"request_id", "ungrounded_numbers": 0}` | a count (no values) of sentences dropped because a number in them appears in no tool result |

- `rows[]`: `{"ref", "index", "contract_id", "contract_number", "city_name", "status",
  "start_date", "end_date", "annual_rent"}` — at most 50; only contracts the caller may read.
  `index` is the `[n]` the answer uses to cite that row; `status` is `active`, `expired`,
  `renewed` or `not_started`; dates ISO or `null`; `annual_rent` a number or `null`.
- `summary`: count → `{"count", "by_status"}`; aggregate →
  `{"op", "value", "contracts_with_rent"}`. The count covers every matching contract, also
  when `rows` holds only the first 50. `by_status` (2026-12-27) is an object with one whole
  number per status counted (`active`, `expired`, `renewed`, `not_started`; only the statuses of the filter,
  a zero included). It comes from the same query as `count` and adds up to it; the client
  refuses a result where it does not, and shows the parts only when there are two or more.
- `citations` entries may have `page: null` (a row of a list, not a page of a passage).
- A sentence with a number found in no tool result is dropped before it
  streams, like an uncited sentence; with nothing left the answer is the "no information"
  sentence. `ungrounded_numbers` is an internal count for evaluation and audit: the client
  validates it as an integer and never shows it (F-130).
- `search_passages` sends a `results` event only when the question's city was passed to the
  search: `{"tool": "search_passages", "rows": [], "filters": {"status": "active", "cities": [...]}}`
  (`status`: the one searched, `active` unless the question asks for others; until 2026-12-31
  always `any`).
  `rows` is always empty (the passages are the citations); `cities` as below, `[]` when no city
  the user may read has that name. The client shows the chips only.
- Unknown events stay ignored, so the P-21F client keeps working without change.

### `results.filters` (F-135)

Every `results` event carries the filters the tool **applied**, built by the server from the same
normalized filters as the «المرشحات المطبقة» text the model reads; never from the model's text or
the question. Fixed keys only:

| Key | Value |
|---|---|
| `status` | `"active"`, `"expired"`, `"renewed"`, `"not_started"` or `"any"` (present unless `statuses` is) |
| `statuses` | A count over several statuses (`count_contracts` with `statuses`), or a list that found no active contract of the named tenant, unit or showroom (`list_contracts`): two or three statuses, in the order `active`, `expired`, `renewed`, `not_started`. Never together with `status`; one status is sent as `status`, all four as `"any"` |
| `cities` | Arabic names of the matched cities, among the cities the user may read only (`[]` when the asked city matched none; absent without a city filter) |
| `start_from`, `start_to`, `end_from`, `end_to` | ISO dates (`2031-01-01`), Hijri already converted |
| `rent_min`, `rent_max` | numbers |

No free text (tenant, unit) and no IDs. The client checks the keys and types and shows the filters
as read-only chips above the result (below).

### Agentic results as used by the frontend (P-23F)

Follows the additions above. `src/api/chat.ts` checks each `results` event field by field; a
malformed one is dropped with a neutral note and does not fail the text answer. The screen inserts
each result where it arrives in the stream (after any text streamed before it). List → table
(≤ 50 rows, «يُعرض أول N» when `summary.count` is larger), count → a number, aggregate → riyals.
Citations with `page: null` open the contract page. `done.ungrounded_numbers` is used only as a
non-negative integer count and never shown or kept; any other value is ignored and does not fail
the answer (F-130).

A `429` from `POST /api/chat` shows «وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد N ثانية» with N
from `Retry-After` (whole seconds, 1 to 86,400; anything else gives «… بعد قليل.»), puts the
question back in the input and never retries by itself.

Applied filters (F-135): each `results` event with `filters` shows read-only chips above the
result (`ul` «المرشحات المطبقة»): «الحالة: ساري | منتهي | منتهي — تم تجديده | الكل», one
«المدينة: …» per city (none for `[]`), «تبدأ من/حتى», «تنتهي من/حتى» with the ISO date as sent,
«الإيجار من/حتى» in riyals with Arabic-Indic digits. Only what the server sent; the client never
builds or sends filters.

### Chat archive (P-24) — saved conversations

The exact contract is section 9 of
[p24-chat-archive-design.md](p24-chat-archive-design.md#9-the-exact-contract-for-the-frontend).
In short:

- `POST /api/chat` takes `"save": true` and, to continue, `"conversation_id"`. With `save` the
  body holds **one** message, the new question; the server reads the earlier turns from the
  stored conversation. Without `save` nothing changes for the client.
- `done` then carries `"saved": true` and `"conversation_id"`, or `"saved": false`
  («لم تُحفظ هذه المحادثة»), or neither key for a greeting that starts no conversation.
- `409` with `conversation_limit` (200 conversations) or `conversation_full` (100 messages);
  `404` for a conversation that is not the caller's.
- `GET /api/chat/conversations`, `GET /api/chat/conversations/{id}`,
  `DELETE /api/chat/conversations/{id}`, `DELETE /api/chat/conversations`.
- A reopened answer may be `"hidden": true` (no content): show
  «هذا الرد يستند إلى عقود لم تعد ضمن صلاحياتك». Beside a shown answer:
  «القيم كما كانت في تاريخ الرد» with its date. Reopened citations have no snippet;
  their `status` is the one of the day of reopening.

## 6. Contract page panel (citations)

**`GET /api/contracts/{contract_id}/pages/{page_number}`** — permission `contract:read`.

```json
{ "contract_number": "SYN-1001", "page_number": 4, "text": "…" }
```

Used by a citation chip. The same scoping as `/contracts/{id}` applies: a contract the caller may
not see, a missing page, a malformed UUID, and a page outside the document all return the same
`404`. The page text is as sensitive as the contract; no excerpt is cached by the frontend beyond
the open panel, and the panel is closed by Escape or its close button.

### Page images (F-141, backend built; migration 0035)

For the frontend agent. The picture of a page is the independent source beside a value on
the terms screen; the page text endpoint above is still not built.

- `GET /api/contracts/{contract_id}/pages/{page_number}/image` — permission
  `contract:read`. `200` with `Content-Type: image/png` (8-bit grayscale, 150 dpi; an A4
  page is 1241 × 1754 pixels, about 50 to 220 KB): the page of the contract's **current**
  document. `page_number` is 1 to the contract's `page_count`; the `page` of each reading
  of `GET /api/admin/contracts/{id}/terms` is such a number.
- One `404`, with the usual body, for a malformed ID or page number, an unknown contract,
  one the caller cannot read (also a waiting one, for a reader), a page the document does
  not have, and a picture that is not stored yet. Show «لا توجد صورة لهذه الصفحة»; never
  show extracted text in its place.
- `Cache-Control: private, no-store`. Fetch it with the session cookie, show it from an
  object URL and revoke that URL when the panel closes; write nothing to storage or to a
  cache. Every served picture is audited as a read of the contract, so fetch a page when
  it is shown, not all pages in advance.
- **New `409` on the confirmation routes:** `PUT /api/admin/contracts/{id}/terms` and
  `POST /api/admin/pending/{id}/confirm` answer `409` with `error.code` `no_page_images`
  while the contract's current document has no picture of every page (a document loaded
  before this change, or not loaded yet). It is not the stale-form `409` (`error.code`
  `conflict`): do not reload and retry; say that the pages are not ready and that an
  administrator must run the backfill.
- `POST /api/admin/page-images/backfill` — permission `contract:reprocess`. Body
  `{"limit": 1 to 500}` (default 50). `200` `{"queued": n, "missing": m}`: `n` jobs were
  queued by this call; `m` current documents the caller can read still lack pictures
  (those already queued included). Call it again until `missing` is 0. No screen uses it yet.
- In development the seeded contracts have an empty gray placeholder as every page: the
  seed has no PDF to render. Contracts that went through ingestion have real pictures.

## 7. Mocks and their files

| File | Stands in for | Screen |
|---|---|---|
| `frontend/src/mocks/admin.ts` | `GET /api/admin/pending-contracts`, `GET /api/cities`, `POST /api/admin/contracts/{id}/city`, `GET /api/admin/cities`, `GET /api/admin/users` | Pending queue, city list, users |
| `frontend/src/mocks/chat.ts` | `POST /api/chat` (streamed), development only with `VITE_CHAT_MOCK=1` (P-21F) | Chat |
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
  One accepted exception (OPEN-32, Architect 2026-12-27): `q` of `GET /api/contracts` and
  `GET /api/admin/contracts` travels in the query string of a `fetch` call. It is never in
  the page's own address, a link, browser storage or a log.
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
{ "query": "string, 1–500 characters after trimming", "limit": 10, "status": "active" }
```

`limit` is optional, an integer from 1 to 20 (default 10). `status` (2026-12-31) is optional:
`active`, `expired`, `renewed`, `not_started` or `any` (the default); the screen sends `active`. A
contract whose whole number stands in the query is found whatever the status. Unknown fields are rejected with `422`.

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
      "newer_version_pending": false,
      "status": "active"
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
