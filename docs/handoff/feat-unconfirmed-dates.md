### «مستخرج آليًا — غير مؤكد» beside unconfirmed dates (frontend) — 2026-12-23
- Branch `feat/unconfirmed-dates` from `main`. Field read from the API code:
  `ContractOut.unconfirmed: list[Literal["effective_from", "effective_to"]]`
  (`src/lease_rag/api/contracts.py`), on the list and the detail.
- Parser (`frontend/src/api/contracts.ts`): strict. The field must be an array of the two known
  names, each at most once, each naming a date that is present; otherwise the contract is
  malformed (detail: the generic error; list: the page is refused), never shown as confirmed.
- Display: `ContractDate` (`frontend/src/components/UnconfirmedDate.tsx`) adds the mark after the
  date in the contracts list «المدة» column and on the contract page. Chat rows and rent are
  untouched.
- Tests: Vitest (list mark, detail mark on the flagged date only, five malformed shapes refused),
  252 passed; tsc and ESLint clean. E2E `e2e/unconfirmed-dates.spec.ts`: the seed has no
  extracted dates, so the spec rewrites only `unconfirmed` in the real API answers; list and
  contract page marked, axe none on both; plus a no-flag case. Full local suite 25 passed,
  7 skipped; the new spec 3 of 3.
- Open: nothing.
