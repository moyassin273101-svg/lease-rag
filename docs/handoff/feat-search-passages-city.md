### City filter for `search_passages` — 2026-12-23
- Branch `feat/search-passages-city` from `main`. No migration, no new grant.
- Origin of the change: another agent session (stopped by the project lead) left this work
  uncommitted in a temporary worktree and pushed nothing. The diff was taken over, reviewed line
  by line and tested here; one frontend line was reformatted.
- The chat tool `search_passages` takes an optional `city`, matched like the other tools' city
  filter (Arabic, English or code, with or without «ال») against the cities the caller may read
  only. The matched IDs are a parameter of the keyword and the vector candidate queries, inside
  RLS: the filter narrows, never widens. A name that matches no readable city searches nothing.
- With a city, the tool sends a `results` event (`tool: search_passages`, `rows: []`, `filters`
  with `status: any` and `cities`). Without one it sends none, as before. The tool text for the
  model names matched cities only.
- Prompt rule 6: a city the question names is passed to `search_passages` too.
- Frontend (small, needed so the strict parser does not drop the new event): `parseResults`
  accepts the event (no rows, filters required); the screen shows the chips only.
  `docs/design/frontend-api-needs.md` describes the event.
- Tests: unit (schema, prompt); DB (read_all user in Arabic, without the article, and in
  English; a city reader asking for another city gets the same answer as for a city that does
  not exist, with no name; the vector arm); Vitest (parser).
- Local run: ruff, mypy, 758 tests (unit and the search and chat DB files). The frontend checks
  were not run locally; CI runs them.
- Open: whether the model passes the city is not measured; the live eval was not run.
