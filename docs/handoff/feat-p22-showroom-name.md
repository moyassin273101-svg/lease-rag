### P-22: showroom name (migration 0034) — 2026-12-24
- Branch `feat/p22-showroom-name` from `main` after #68 (P-21) merged. Plan:
  `docs/design/p22-p24-plan.md`, part P-22, with the OPEN-27 decisions; what differs from the
  plan is in its "As built" table.
- Migration `0034_showroom_name.sql`, additive: `app.contract_documents.showroom_suggested`
  and `app.contracts.showroom_name` (text, each with a check: 1 to 120 characters, trimmed,
  single spaces, no control or format character, no path separator); column privileges for
  the two definer roles only; `ingest.enqueue_document` / `ingest.enqueue_version` with the
  showroom as a last argument (the functions of 0023 stay); `authz._terms_problem` and
  `authz._write_terms` of 0033 restated for the optional `showroom_name` key. No new table, no
  new permission, no index, no FORCE lift.
- `domain/showroom.py`: the one normalization (last path segment, one trailing `.pdf`, NFC,
  tatweel removed, single spaces; a control or format character, an empty result or more than
  120 characters gives no name). Used by the registration tool and by the API for a typed name.
- API: `showroom_name` on the contracts list and page, in `unconfirmed` while it is only the
  suggestion; `showroom: {name, suggested}` on `GET /admin/contracts/{id}/terms`; optional
  `showroom_name` in the terms of `PUT …/terms` and of the first confirmation. Review state:
  a version that arrived after the confirmation under another file name. Chat: `showroom`
  filter, the name in the rows the model reads and in `get_contract`; nothing new in the
  `results` event. All documented in `docs/design/frontend-api-needs.md`.
- Frontend, in this PR because the contracts parser is strict: `showroom_name` and the new
  `unconfirmed` name are accepted; the contracts list (column «المعرض», after the city) and
  the contract page show the name with the existing mark. The terms screen (#69) is not
  touched and must accept the new `showroom` key of the terms `GET`.
- Verified on a local test database of this session (synthetic seed, never the dev DB): ruff,
  mypy; the unit suite; the new `tests/db/test_showroom.py` and the changed catalog, terms,
  contracts, ingestion, chat-tool and admin DB tests; frontend `tsc`, ESLint and Vitest. The
  full DB suite and the end-to-end specs are left to CI.
- For the Architect: (1) a changed showroom name alone needs no reason; (2) no stored match
  key and no index (rule 13); (3) before the terms are confirmed the chat filter matches the
  suggested name, as the list shows it; (4) the name is in the audit detail of the terms
  confirmation (old, suggested, new), as the plan says, although a file name may be a
  person's name; the registration audit holds only a flag.
- Architect review of #73 (2026-12-24): the four points above are approved. One Medium fix:
  a confirmation without the `showroom_name` key left the name empty and the reads then hid
  the suggestion. Read rule now, in the list, the contract page, the chat rows and the chat
  filter: while the contract has no name, the current version's suggestion is shown and
  listed in `unconfirmed`, also after the terms are confirmed. No schema change. Test:
  `test_a_confirmation_that_does_not_name_the_showroom_keeps_the_suggestion_visible`.
  Also: the unit test file is `tests/unit/test_showroom_name.py` (CI collects both test
  folders together; two files named `test_showroom.py` failed the first run).
- Not built here: the reader view of OPEN-28, a showroom filter on the contracts list, the
  name on chat `results` rows, the showroom field of the terms screen (#69).
