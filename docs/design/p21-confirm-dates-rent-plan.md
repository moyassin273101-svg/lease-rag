# P-21 plan — the administrator confirms the dates and the rent

Status: plan, decisions of OPEN-26 included (2026-12-23); nothing here is built. Closes F-139 (High, blocks real data).
Builds on the confirmation step of P-15 (`authz.confirm_contract`, migration 0024, OPEN-23).
Synthetic data only; local development only. To be built on its own branch after #63.

## Problem

Ingestion reads the start date, the end date and the annual rent from the document
(`start_date_gregorian`, `end_date_gregorian`, `annual_rent` in `app.contract_fields`). Since
#63 the contracts list, the derived status and the chat tools use these extracted values when
the contract row has none. No person has checked them: a misread end date makes an ended
contract "active" and a misread rent enters every total. The contracts API marks such dates
(`unconfirmed`), which shows the gap but does not close it.

## Rule

The step that confirms a waiting contract (city and number) also confirms or corrects the start
date, the end date and the annual rent, in the same database function and the same audit row.
After it, the confirmed values are the contract's values; extraction never overwrites them.

## Decisions (OPEN-26, project lead, 2026-12-23)

1. Only administrators correct the terms of a confirmed contract. A reason is required. The
   audit row holds the old and the new values.
2. A contract is confirmed without an end date or a rent only when the administrator marks that
   value «غير مذكور في العقد». A value is never silently empty.
3. Contracts confirmed before this step are reconfirmed one by one, no bulk. The screen shows
   the PDF page beside the values.
4. A reprocessing that reads a different value keeps the confirmed value in effect and flags the
   contract «يحتاج مراجعة» until an administrator decides.
5. The Hijri start date and end date are confirmed too, when the document has them.
6. Only administrators do the first confirmation, as it now confirms the terms: the
   confirmation requires `contract:confirm_terms` (administrator role only) in addition to
   `contract:assign_city`.

## Data (one additive migration)

- `app.contracts` keeps `effective_from` and `effective_to` (they exist, with the check
  `effective_to >= effective_from`). New columns:
  - `annual_rent numeric(14,2) NULL CHECK (annual_rent >= 0)`;
  - `start_hijri text NULL`, `end_hijri text NULL` (`YYYY-MM-DD`, checked by pattern; stored as
    written in the document, not converted);
  - `end_not_stated boolean NOT NULL DEFAULT false`, `rent_not_stated boolean NOT NULL DEFAULT
    false`, with checks: a "not stated" value has no value, and a confirmed contract has, for
    the end date and for the rent, either a value or the mark (decision 2). The start date is
    always required;
  - `terms_confirmed_at timestamptz NULL`, `terms_confirmed_by uuid NULL` (foreign key to
    `app.users`, indexed, rule 13);
  - `terms_review_needed boolean NOT NULL DEFAULT false` (decision 4), with a partial index for
    the review queue.
- No change to `app.contract_fields`: the extracted values stay as the lineage (page, offsets)
  of what the document says. Ingestion gains one rule, `end_date_hijri`, as `start_date_hijri`.
- Column grants: `lease_authz_definer` gets `UPDATE` on the new columns and on the two dates.
  `lease_app` gets no new write. The loader role gets no write on them either: the review flag
  is set by a definer function the loader may call (below).
- RLS: unchanged. The new columns are on `app.contracts`, already `ENABLE` and `FORCE`.

## Functions (SECURITY DEFINER, as 0024)

- `authz.confirm_contract(p_contract_id, p_city_id, p_contract_number, p_terms jsonb)` replaces
  the three-argument function. `p_terms` has fixed keys only: `start_date`, `end_date`,
  `annual_rent`, `start_hijri`, `end_hijri`, `end_not_stated`, `rent_not_stated`. It
  requires `contract:assign_city` and `contract:confirm_terms` (decision 6); same order of
  checks, same answers, plus:
  `invalid_terms` (unknown key, wrong type), `invalid_dates` (no start date, end before start,
  a year outside 1950–2100, a Hijri date outside the pattern), `invalid_rent` (negative or out
  of range), `terms_incomplete` (no end date and no mark, or no rent and no mark, or both a
  value and its mark).
- `authz.confirm_contract_terms(p_contract_id, p_terms jsonb, p_reason text)`: the terms of a
  contract whose city and number are already confirmed. It serves three cases with one rule
  set: the first confirmation of the terms of a contract confirmed earlier (decision 3, one
  contract per call; no function takes a list), a later correction (decision 1), and the
  decision on a contract flagged for review (decision 4; it clears the flag). The reason is
  required when a confirmed value changes (`reason_required`; 3–300 characters), and optional
  when the terms are confirmed for the first time or kept as they are.
  Permission: a new permission `contract:confirm_terms`, granted to the `administrator` role
  only (decision 1; a permission check, not a role-name check).
- `authz.flag_terms_review(p_contract_id)`: called by the loader after a successful extraction
  of a contract whose terms are confirmed. It compares the new current run's start date, end
  date, rent and Hijri dates with the confirmed values and sets `terms_review_needed` when one
  differs. It changes no confirmed value (decision 4). Audited (`contract.terms_review`),
  identifiers only.
- Audit (`contract.confirm`, `contract.terms_confirm`): actor, contract, and for each value the
  extracted value, the old value and the new value; whether the person kept or changed the
  extracted value; the "not stated" marks. The reason is free text typed by an administrator:
  it is stored in the audit detail, limited in length, and never written to the application
  log (rule 11).

## Reads

- The statements changed by #63 keep `COALESCE(row value, extracted value)` until the terms are
  confirmed; once `terms_confirmed_at` is set, only the row's values are read (a value marked
  "not stated" is empty and stays empty, whatever extraction reads).
- `unconfirmed` (contracts API, #63): the names of the values shown that are extracted while
  `terms_confirmed_at` is null. It gains `annual_rent`.
- `needs_review` (new, boolean) on the contracts list and the contract page: decision 4. Shown
  to every reader of the contract as «يحتاج مراجعة»; only administrators can act on it.
- `_FACTS` reads the rent the same way: `COALESCE(c.annual_rent, extracted rent)`, and from the
  current extraction run only (today the rent, the lessee and the unit sub-queries ignore the
  run; fixed in the same change).
- Chat: the `results` rows gain `unconfirmed` (list of `start_date`, `end_date`,
  `annual_rent`). The frontend parser accepts exact keys only, so the API change and the
  frontend change ship together (`docs/design/frontend-api-needs.md`). The tool text given to
  the model marks an unconfirmed value («غير مؤكد») so an answer can say so; eval questions.

## API and screen

- `GET /admin/pending` items gain the extracted start date, end date, rent and Hijri dates,
  each with its page number.
- `POST /admin/pending/{id}/confirm` takes the terms object (all keys required, values
  nullable).
- `GET /admin/terms` (new): the contracts whose terms are not confirmed, and those flagged for
  review, with the extracted values, the confirmed values and the page numbers.
  `PUT /admin/contracts/{id}/terms`: the terms object and `reason`.
- The page beside the values (decision 3): the screen shows the PDF page of each value. The
  API has to serve a page of the current document to an administrator who can read the
  contract; whether an endpoint for that exists is checked first when the build starts, and a
  new one follows the IDOR rules (lookup scoped to the caller, `404` for missing and forbidden).
- Identity and permission from the session only; missing and forbidden both answer `404`.

## Reprocessing

A new version or a reprocessing re-extracts the fields. The confirmed values on the row stay in
effect. The loader calls `authz.flag_terms_review`; a difference flags the contract until an
administrator confirms the terms again (keeping or changing them).

## Tests

- DB: each refusal code; a city reader and a user without the permission get the same refusal
  as today; only a holder of `contract:confirm_terms` corrects; a change without a reason is
  refused; a contract cannot be confirmed with a silent empty end date or rent; the audit row
  holds old, new and extracted values; a confirmed value wins over a later extraction and the
  contract is flagged; the flag clears on the administrator's decision; `unconfirmed` is empty
  after confirmation; `lease_app` and the loader cannot update the new columns directly;
  catalog tests (function count, grants, policies, snapshot).
- API: body validation, `404` for a contract outside the caller's reach.
- Chat: totals use the confirmed rent; the mark appears only on unconfirmed values.

## Build order (each its own PR)

1. Migration, functions, DB tests.
2. API (pending items, confirm, terms list, terms update, `needs_review`, `unconfirmed` with
   rent) and loader call; frontend-api-needs.md updated for the frontend agent.
3. Chat rows `unconfirmed` and the model text, together with the frontend parser change.

## As built (PR `feat/p21-confirm-terms`, migration 0033)

Built in one PR (migration, functions, API, read side). Where it differs from the plan above:

| Plan | As built | Why |
|---|---|---|
| The loader calls `authz.flag_terms_review`; a stored flag | No stored flag and no loader call. The row keeps the extraction run the terms were confirmed against (`terms_confirmed_run_id`); "needs review" is derived at read time: the current run is another one and it read a value that differs from the confirmed one | The loader gets no new privilege and cannot forget the call; a reprocessing that reads the same values flags nothing. A value the new run did not read is not a difference |
| `POST /admin/pending/{id}/confirm` requires the terms | `terms` is optional for now. Without it the contract is confirmed as before, its dates stay `unconfirmed`, and it waits in `GET /admin/terms` | The current frontend sends no terms; making it required would break the confirmation screen on the day this merges. To be made required when the frontend sends terms |
| `GET /admin/pending` items gain the extracted terms | New `GET /admin/contracts/{id}/terms` (confirmed terms and the readings with page numbers), for waiting and confirmed contracts alike | The frontend parser of the pending list accepts exact keys only; a new key would drop every row |
| `needs_review` on the contracts list and page; `unconfirmed` gains `annual_rent` | Not in this PR. `needs_review` is on `GET /admin/contracts/{id}/terms` and as `state` in `GET /admin/terms` | Same exact-keys parser on the contracts list; the contracts API returns no rent (OPEN-28: readers do not see it) |
| Chat `results` rows gain `unconfirmed` | Not in this PR (build order step 3) | Needs the frontend parser change in the same release |
| The audit row holds old, new and extracted values | Old and new values and the reason. Not the extracted values | The function would need to read `app.contract_fields`; the definer has no access to that table and none was added (rule 12). The extracted values stay in `contract_fields` with their run |
| `contract:assign_city` alone may confirm (was "still open") | Decided (OPEN-26, 6): `authz.confirm_contract` also requires `contract:confirm_terms` | — |
| (not in the plan) | A version token: `GET …/terms` returns `version` (opaque, over the current extraction run and the last confirmation, from `authz.terms_version`); `PUT …/terms` and the first confirmation with terms must send it; the function compares it under the row lock and refuses a stale one (`409`). The run recorded as confirmed is the run the token was checked against | Architect review of #68: without it a reprocessing that ended between loading and sending was recorded as reviewed (decision 4 broken), and two administrators could overwrite each other |

Also built: the Hijri end date is extracted (`end_date_hijri`), so decision 5 has a reading to
show; the rent sub-query of the chat facts reads the current run only.

Not built, still needed before F-139 can close: the frontend screen (page beside the values,
decision 3), `terms` required on the first confirmation, the chat rows' `unconfirmed` mark.
