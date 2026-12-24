### P-21: the administrator confirms dates and rent — 2026-12-24
- Branch `feat/p21-confirm-terms`. Fix for F-139 (backend part), decisions of OPEN-26.
- **Stacked on #61** (`feat/user-import`): that PR holds migration 0032, this one 0033, and
  the runner refuses a gap. Merge #61 first; until then this PR's diff also shows #61.
- Migration `0033_confirm_terms.sql` (additive): columns on `app.contracts` (`annual_rent`,
  `start_hijri`, `end_hijri`, `end_not_stated`, `rent_not_stated`, `terms_confirmed_at`,
  `terms_confirmed_by`, `terms_confirmed_run_id`) with check constraints (a confirmed contract
  has a start date, and for the end date and the rent a value or its mark, never both, never
  neither); permission `contract:confirm_terms` on the administrator role; functions
  `authz.confirm_contract_terms`, `authz.confirm_contract_with_terms` and four helpers;
  `authz.confirm_contract` also requires the new permission (decision 6).
- The migration lifts FORCE on `app.permissions` and `app.role_permissions` to add the
  permission row and sets it again in the same transaction, as 0013 did. It is in
  `APPROVED_FORCE_LIFT` (`tests/unit/test_migrations.py`); approved by the Architect in the
  review of #68 (2026-12-24), for these two tables only.
- Only the two functions write the terms: `lease_app` and the loader have no `UPDATE` on the
  columns. The definer got `UPDATE` on those columns only; no new `SELECT`.
- Reads: once `terms_confirmed_at` is set, the contracts list, the contract page and the chat
  facts read the row only (dates and rent); before that, as #63 (extracted values, marked
  `unconfirmed`).
- API: `GET /admin/terms`, `GET` and `PUT /admin/contracts/{id}/terms`, optional `terms` on
  `POST /admin/pending/{id}/confirm`. Described for the frontend agent in
  `docs/design/frontend-api-needs.md`. No existing response shape changed.
- Differences from the plan, with reasons: `docs/design/p21-confirm-dates-rent-plan.md`,
  section "As built".
- The reason of a correction is free text typed by an administrator and is stored in the audit
  row's detail (decision 1). It is not written to any log.
- Ingestion: `end_date_hijri` is extracted.
- Tests: `tests/db/test_confirm_terms.py` (every refusal code, permission, unreadable and
  missing contract, constraints, audit, first confirmation, review after another run, API);
  catalog tests updated (76 functions, snapshot); the test reset clears the new columns.
- Verified locally on an own test database (compose project `lease-rag-p17`): Ruff, mypy, the
  unit suite, and the DB test files touched by the change. The full DB suite was left to CI.
- F-139 stays open: the frontend screen, `terms` required on the first confirmation and the
  chat rows' mark are not built. HANDOFF.md is not edited here (no new finding).

### Architect review of #68 — 2026-12-24
- Medium, fixed: the confirmation recorded the document's current run at write time, not the
  run the administrator saw. Now `GET /admin/contracts/{id}/terms` returns an opaque `version`
  (`authz.terms_version`: the current run and the last confirmation); `PUT …/terms` and the
  first confirmation with terms must send it; it is compared under the contract's row lock and
  a stale one is refused (`stale`, `409`), audited, nothing written. The run stored as
  confirmed is the one the token was checked against (read once in the function), so a
  reprocessing that ends later differs from it and asks for review.
- Tests for both races, DB and API: another administrator confirmed in between (sequential,
  and two interleaved connections where the second waits for the row lock); the document was
  read again in between (confirmed contract and first confirmation). The token of an
  unreadable contract is NULL, as for a missing one.

### Review of #68 after the merge of `main` — 2026-12-24
- `main` merged after #61, #66 and #67 (no conflict). Three CodeRabbit threads, each checked
  against the code and fixed:
  - `authz.confirm_contract_with_terms` locked the contract row before the links' advisory
    lock; `authz.confirm_renewal` takes them the other way round, so the two could wait for each
    other. With a renewal link the advisory lock now comes first. Test:
    `test_a_renewal_with_terms_takes_the_links_lock_before_the_row`.
  - `get_terms` read the token and the readings in two statements, so a reprocessing ending
    between them gave the token of one run with the readings of the next (shown only; a write
    was refused as stale). The readings are now a column of the same statement. No race test:
    the existing readings test covers the statement.
  - Date rules: a date line now stops at the next «تاريخ» label (an end date that is not stated
    no longer takes the start date of the same line; this applies to the Gregorian and Hijri
    start and end rules), and the Hijri end date is also read from a following line that starts
    with «الموافق». Two unit tests.
- Follow-up asked by the Architect (the same gap at the start date): the Hijri start date is
  read from a following «الموافق» line too, tied to the start label. The old loose rule (any
  «الموافق» followed by a date, anywhere on the page, taken as the Hijri start date) is removed:
  it took the Hijri date of the end line, or of a preamble, for the start date. A document whose
  only Hijri date is outside the start line now gives no Hijri start reading; the administrator
  types it. Test: `test_the_hijri_start_date_is_read_from_the_line_after_the_gregorian_one`.
