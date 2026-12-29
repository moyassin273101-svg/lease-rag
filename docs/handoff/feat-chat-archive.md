# feat/chat-archive

Session note, 2026-12-30. Order: Architect's message of 2026-12-30, item 5 (P-24, approved to
build with corrections a to e). Built on top of `feat/chat-courtesy` (#92), because the archive
stores courtesy turns; the PR is opened as a draft after #92 is merged.

## What is built

- Migration `0038_chat_archive.sql`: `app.chat_conversations`, `app.chat_messages`,
  `app.chat_message_sources`, `app.chat_message_scope_cities`; owner-only policies; column
  grants and row-limited policies for the two definer roles; `maint.purge_expired` restated
  with the delete of expired conversations; a trigger that deletes a deactivated user's
  conversations.
- `lease_rag/infrastructure/chat_archive.py`: storing a turn, the access re-check, list, read,
  delete.
- `lease_rag/api/chat_archive.py`: the routes under `/chat/conversations`, and `archived()`,
  which stores a completed turn just before `done`.
- `POST /chat`: `save` and `conversation_id`; history of a saved conversation comes from the
  database.
- Documents: the design (status, "As built"), `database-security.md` (implementation status),
  `frontend-api-needs.md` (pointer to the contract).

## Differences from the reviewed design

1. Deactivation deletes through a trigger on `app.users`, not through `authz.update_user`.
2. `lease_app_rw` holds `DELETE` on `app.chat_conversations`: the first direct delete of the
   runtime role. T47 pins the exception.

## Interpretations

- A scope is stored for every answer of the search path, and on the tools path when a tool
  ran. An answer the model gave without a tool (a fixed sentence) has scope `none`.
- The scope of a city user is every city granted at that moment, plus the city of waiting
  contracts for a holder of `contract:assign_city`; not only the cities a tool's filter named.
- History for the model: at most 10 stored messages, 2,000 characters each, 6,000 together,
  then the setting `chat_history_turns` as before.
- An answer with more than 400 distinct sources is not stored (`saved: false`); the API cannot
  produce one today (5 tool calls of 50 rows).
- A total that included a contract which later moved to another city stays shown while the
  caller holds the same cities: the re-check is about access, not about the value.

## Checks

See the report of the session for the numbers of the last run.

## Open

- The frontend is not built: the page still sends earlier turns and no `save`.
- Query plans for the list, the read and the purge are not attached yet (design 2.2).
- No end-to-end test in the browser.
