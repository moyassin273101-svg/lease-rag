# Session note — feat/showroom-field (2026-12-24)

Showroom name (P-22) in the terms screen and the first confirmation from the city queue. API:
"Showroom name (P-22)" in `docs/design/frontend-api-needs.md` of PR #73.

- `ContractTerms.showroom` is `{name, suggested}`, or `null` when GET terms has no `showroom`
  key (a backend before #73). A present but malformed value rejects the answer.
- One text field «اسم المعرض», shown only when the server reports a showroom. It is prefilled
  with `name`, else `suggested`; a suggestion alone is labelled «مقترح من اسم الملف: …». On
  «يحتاج مراجعة» with a different suggestion: «الاسم المؤكد: … · مقترح من اسم الملف الجديد: …».
- `showroom_name` is always sent in `terms` (PUT and the first confirmation) when the server
  knows the key: text with single spaces, `null` only when the administrator empties the field.
  It is never sent to a server without the key, so this merges before or after #73.
- A changed name alone needs no reason (the reason check compares dates and rent only). A line
  break, format character or path separator is refused before sending (the server's 422 rule).
- Not built here: the name on the contracts list and contract page (#73 builds that).
- Checks: Vitest 292 passed (7 new); tsc and ESLint clean; axe (mocked, with the field) none.
