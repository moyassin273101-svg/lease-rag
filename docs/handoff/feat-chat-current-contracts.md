# feat/chat-current-contracts

Session note, 2026-12-31. Order: Architect's message of 2026-12-31 after #94, item 2: the first of the
three pull requests of [bulk-import-design.md](../design/bulk-import-design.md) section 8.5. The PR
is opened after the deployment package is merged. **It is not merged before the project lead's yes
on OPEN-24.** Synthetic data only.

## What is built

| Part | Where |
|---|---|
| Status with an early renewal (5.0) | Migration `0040_renewal_states.sql` (one definer function, `EXECUTE` for `lease_app_rw`, no table, no grant on a table); `infrastructure/contract_status.py`, the one definition for the list, the page, the admin table, the counts, the search and the chat archive |
| Views (5.1) | `view` and `end_unknown` on `GET /api/contracts` and `GET /api/admin/contracts` |
| Chat and search on current contracts (6.2, 6.3) | `infrastructure/repositories.py`, `chat/tools.py`, `chat/grounding.py`, `api/chat.py`, `api/search.py` |
| The phrase of question 43 | `chat/courtesy.py` |
| Evaluation questions 46 to 53 (6.4) | `tests/db/test_chat_agent_eval_live.py`. Numbers 1 to 45 did not move. A question may change the seeded data for itself; the seed of the development stack is unchanged |

The document itself is on this branch, with what was added to the API of section 8.2 while building.

## For the reviewer

- The day is the day in Riyadh everywhere the status is used; `CURRENT_DATE` is gone from it.
- `authz.is_renewed` and `authz.renewed_contracts` have no caller in the application any more. They
  stay until a later migration.
- When a renewing contract's start date is shown to somebody who reads it only through
  `contract:read_all`, that contract is written to the audit as read, too.
- A repeated term, a word without its article or a word past the sixteenth never starts the rule for
  old contracts.
- `dev/measure_search.py` passed three arguments to a statement that already took four; it works again.

## Checked, and not yet

- Speed at 50,000 and 150,000 passages: section 6.2 of the design.
- In one full run of the tests two hybrid-search tests got no result; they passed in the next full
  run and in 56 runs of that file alone, 16 of them with the vector index vacuumed all the time.
  The cause is not known: open finding F-152, which says what to keep when it comes back.
- **The live evaluation (questions 1 to 53) has not run on this branch.** The Architect allowed it
  once, after the review fixes, over two days if the quota is not enough for one.
- **The screens cannot read the new fields yet:** their parsers refuse unknown keys and statuses
  (section 8.2). The API and the
  screens (#98) therefore reach `main` directly after each other, and the development stack is not
  updated in between. Migration 0040 and the additions to 8.2 are approved (2026-12-31).
