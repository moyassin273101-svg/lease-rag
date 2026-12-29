### Chat: a count over several statuses, and rent questions without a contract — 2026-12-27
- Branch `feat/chat-count-statuses` from `main` after #84. The two misses of the live
  agentic evaluation, approved by the Architect on 2026-12-27 as one small pull request.
- `count_contracts` takes an optional `statuses`: a closed list of `active`, `expired`,
  `renewed` (1 to 3 items). It replaces `filters.status`; repeats are dropped; all three are
  the same as `any`. The result holds the total and a count per status counted. Both come
  from the one statement of `contract_facts` (window aggregates with `FILTER`); nothing is
  added in Python or by the model. `list_contracts` and `aggregate_rent` keep one status.
- `FactFilters.status` became `FactFilters.statuses` (a tuple, `None` for every status);
  `$1` of the statement is a `text[]`. No migration, no new function, no new grant.
- `results` event: `summary` of a count is `{"count", "by_status"}`; `filters` carries
  `statuses` (a list) instead of `status` only for a count over two statuses. The frontend
  parser accepts both forms, refuses parts that do not add up to the total, and shows the
  parts under the number when there are two or more
  (`docs/design/frontend-api-needs.md`, "`results.filters`" and the `summary` line).
- Prompt (`TOOLS_SYSTEM_PROMPT`): rule 6 sends a rent or payment question that names no
  contract, and asks for no list, count or total, to `search_passages`. Rule 8: several
  statuses go in one `count_contracts` call, in `statuses`. No automatic fallback between
  tools.
- The model reads the total alone (the line «عدد العقود المطابقة», as before). With the count
  per status in its text it repeated the parts in every count answer (live run of
  2026-12-28), so the parts go to the user only, in the `results` event.
- Documents in the same pull request, as a separate commit: OPEN-32 is closed as an accepted
  exception (`q` in the query string of `GET /api/contracts` and `GET /api/admin/contracts`
  only; the proxy log check stays a release gate); the pull request that folds the session
  notes is an allowed documents-only exception, only when the project lead asks
  (`.claude/skills/git-workflow/SKILL.md`).
- Verified: see the pull request text for the numbers of the test runs and of the live
  evaluation. Run on the separate, marked test database with synthetic data.
- Open:
  - `AGENTS.md` still says user text never goes in a URL; the exception of OPEN-32 is
    written there by #83 (frontend), not by this branch.
  - The hosted model's free tier allows 100 requests a day: a full run of the 39 questions
    needs most of them, so two full runs on one day are not possible.
- 2026-12-29: updated from `main` twice (after #88 and after #89; one conflict, the open
  decisions table, both rows kept). All 39 questions passed on the final wording. The
  CodeRabbit review gave one thread: the test that only the count takes `statuses` gave
  `ListArgs` an `op` it never accepts, so it would have passed for the wrong reason; each
  model now gets an input that is valid without the list.
