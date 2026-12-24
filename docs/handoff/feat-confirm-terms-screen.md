### Admin screen: confirm contract dates and rent (P-21, frontend) — 2026-12-24
- Branch `feat/confirm-terms-screen` from `main`. API as documented on `origin/feat/p21-confirm-terms`
  (PR #68, not merged), `docs/design/frontend-api-needs.md` "Contract terms".
- Tab «تأكيد التواريخ والأجرة» (`/admin/terms`), shown only with `contract:confirm_terms`; the
  server enforces it.
- Queue (`GET /api/admin/terms`): «بانتظار التأكيد» or «يحتاج مراجعة»; one contract at a time.
- Editor (`GET` / `PUT /api/admin/contracts/{id}/terms`): start and end date, Hijri dates, annual
  rent. Prefilled from the confirmed values, or else from the readings. Each reading has
  «عرض صفحة N»; the page text (`GET /api/contracts/{id}/pages/{n}`, §6) is shown beside the
  form. The API has no page image, so the panel shows the page text.
- Rules: end date and rent are a value or «غير مذكور في العقد», never a silent empty value. A
  reason of 3 to 300 characters is required when a confirmed value changes; keeping the values
  after a review needs none. On 409: «تغيّر هذا العقد منذ فتحه…», the values are reloaded, and
  nothing is resent.
- Strict parsers: terms (real calendar dates, Hijri `YYYY-MM-DD`, rent ≥ 0 with at most two
  decimals, null only with its mark), readings (all five keys, page ≥ 1), queue state.
- Tests: Vitest `src/screens/Terms.test.tsx` (22; suite 269 passed); tsc and ESLint clean. Axe:
  `e2e/terms-axe.spec.ts` with every API answer mocked (queue, editor with a validation error,
  needs-review editor): none.
- Open: (1) the version token Claude Code is adding to GET/PUT and the first confirmation (409
  when stale): read its name from the doc once pushed; not guessed. (2) `terms` in
  `POST /api/admin/pending/{id}/confirm` (the first confirmation from the city queue): not sent
  yet. (3) An E2E against the real API after #68 merges. Draft PR until then.
