### «كل المدن» in the header; no empty range chip (frontend) — 2026-12-23
- Branch `fix/header-all-cities` from `main`. Changed `frontend/src/components/Account.tsx`,
  `frontend/src/components/ChatResults.tsx` and their Vitest files.
- Header: a user whose `/me` permissions include `contract:read_all` sees «كل المدن» instead of
  «لا توجد مدن مسندة إليك». Display only; the server still decides what each request may read.
- Applied-filter chips: a date or city value that is empty or blank, or a rent that is not a
  finite number, makes no chip, so a label such as «من» never shows without its value.
- Verification: Vitest 232 passed (new: header for `contract:read_all`; `filterChips` with
  empty values); tsc, ESLint and `scripts/ci/check_docs.py` pass.
- Open: nothing.
