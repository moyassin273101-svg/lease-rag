# P-21 plan — the administrator confirms the dates and the rent

Status: plan only (2026-12-23); nothing here is built. Closes F-139 (High, blocks real data).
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

## Data (one additive migration)

- `app.contracts` keeps `effective_from` and `effective_to` (they exist, with the check
  `effective_to >= effective_from`). New: `annual_rent numeric(14,2) NULL CHECK (annual_rent >=
  0)` and `terms_confirmed_at timestamptz NULL`, `terms_confirmed_by uuid NULL` (foreign key to
  `app.users`, indexed, rule 13).
- No change to `app.contract_fields`: the extracted values stay as the lineage (page, offsets)
  of what the document says.
- Column grants: `lease_authz_definer` gets `UPDATE (effective_from, effective_to, annual_rent,
  terms_confirmed_at, terms_confirmed_by)` on `app.contracts`. `lease_app` gets no new write.
- RLS: unchanged. The new columns are on `app.contracts`, already `ENABLE` and `FORCE`.

## Functions (SECURITY DEFINER, as 0024)

- `authz.confirm_contract(p_contract_id, p_city_id, p_contract_number, p_start date, p_end date,
  p_annual_rent numeric)` replaces the three-argument function. Same permission
  (`contract:assign_city`), same order of checks, same answers, plus: `invalid_dates` (end
  before start, or a year outside 1950–2100) and `invalid_rent` (negative, or above the column's
  range). A null date or rent is allowed and means "not stated in the document"; it is confirmed
  as empty.
- `authz.correct_contract_terms(p_contract_id, p_start, p_end, p_annual_rent)` for a contract
  that is already confirmed (the 49 on the development database, and later corrections). The
  permission is an open question below.
- Audit (`contract.confirm`, `contract.terms_correct`): actor, contract, and for each of the
  three values the extracted value, the old value and the new value, and whether the person
  kept or changed the extracted value. These are contract data, not personal data; no free text.

## Reads

- The three statements changed by #63 keep `COALESCE(row value, extracted value)`. `unconfirmed`
  becomes: the value shown is extracted and `terms_confirmed_at` is null.
- `_FACTS` reads the rent the same way: `COALESCE(c.annual_rent, extracted rent)`, and from the
  current extraction run only (today the rent, the lessee and the unit sub-queries ignore the
  run; fixed in the same change).
- Chat: the `results` rows gain `unconfirmed` (list of `start_date`, `end_date`, `annual_rent`).
  The frontend parser accepts exact keys only, so the API change and the frontend change ship
  together (frontend agent). The tool text given to the model marks an unconfirmed value
  («غير مؤكد») so an answer can say so; eval questions for it.

## API and screen

- `GET /admin/pending` items gain the extracted start date, end date and rent, each with its
  page number, so the administrator checks them against the page.
- `POST /admin/pending/{id}/confirm` takes `start_date`, `end_date`, `annual_rent` (each
  nullable, all three required keys). `PUT /admin/contracts/{id}/terms` for the correction.
- Identity and permission from the session only; missing and forbidden both answer `404`.
- The confirmation screen shows the three values prefilled with the extracted ones (frontend).

## Reprocessing

A new version of the document re-extracts the fields. The confirmed values on the row stay. When
the new extraction differs from the confirmed value, the contract is listed for review
(`newer_version_pending` exists; whether a difference alone reopens the confirmation is an open
question below).

## Tests

- DB: each refusal code; a city reader and a user without the permission get the same refusal as
  today; the audit row holds old, new and extracted values; a confirmed value wins over a later
  extraction; `unconfirmed` is empty after confirmation; `lease_app` cannot update the new
  columns directly; catalog tests (function count, grants, snapshot).
- API: body validation, `404` for a contract outside the caller's reach.
- Chat: totals use the confirmed rent; the mark appears only on unconfirmed values.

## Open questions (OPEN-26 in `docs/security/database-security.md`)

1. Who may correct the terms of an already confirmed contract: the holders of
   `contract:assign_city`, or a new permission?
2. May a contract be confirmed with an empty end date or an empty rent, or must the
   administrator enter them?
3. The contracts confirmed before this step (no `terms_confirmed_at`): confirmed one by one, or
   accepted in bulk by an administrator?
4. After a reprocessing reads a different date or rent than the confirmed one: only a flag, or
   back to the confirmation queue?
5. Is the Hijri start date confirmed too, or only shown?
