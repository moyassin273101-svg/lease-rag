# P-24 — Chat archive: exact contract and migration design

Status: **design for review, nothing built.** Branch `docs/p24-chat-archive-design`, no PR.
Written 2026-12-29 against OPEN-29 as decided on 2026-12-23 and the plan in
[p22-p24-plan.md](p22-p24-plan.md) (section "P-24 — Chat archive"). Where this document and the
plan differ, the difference is listed in section 8 for the Architect.

The decisions it builds on (OPEN-29, not reopened here):

1. A conversation is kept 90 days from its last message.
2. Owner only: no one else reads a conversation, administrators and `contract:read_all` included.
3. Saving is on by default. «لا تحفظ هذه المحادثة» makes a conversation that is never written.
4. The whole answer is hidden when a contract it cites is no longer readable by the owner.
5. A user's conversations are deleted when the user is deactivated.
6. Limits: 200 conversations per user, 100 messages per conversation; at the limit a new one is
   refused, nothing is deleted silently.
7. Chats are in backups (30 days). No column encryption now.

## 1. What is stored, and what is not

Stored per conversation: the owner, a title, three timestamps. Stored per message: who spoke,
the text, for an answer its `results` events, and one row per contract the answer shows.

- The answer text is the text **sent to the user after grounding**. Raw model output, dropped
  sentences, the prompt, tool arguments and tool outputs are never stored.
- The cited passage text and the snippet are **not** stored. A citation is stored as contract
  and page only.
- A request that is refused, rate limited, failed, timed out or cut by the client stores
  nothing: not the question either.
- A courtesy answer (`lease_rag.chat.courtesy`) is stored like any answer; it has no source.
- A conversation with `save: false` is never written, in no table.

Archived answers are contract-derived data (CLAUDE.md rule 8). The text and the `results` hold
contract numbers, dates and rents, so they follow the access re-check of section 5 on every read
and are never returned on trust.

## 2. Migration `0038_chat_archive.sql` (additive)

Works as `lease_db_owner` like every migration. New tables only, two functions replaced.
No existing column changes. Not destructive.

### 2.1 Tables

```sql
CREATE TABLE app.chat_conversations (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id   uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    title           text        NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
    message_count   integer     NOT NULL DEFAULT 0 CHECK (message_count BETWEEN 0 AND 100),
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_message_at timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL DEFAULT now() + interval '90 days',
    UNIQUE (id, owner_user_id),
    CHECK (expires_at = last_message_at + interval '90 days')
);

CREATE TABLE app.chat_messages (
    conversation_id uuid        NOT NULL,
    owner_user_id   uuid        NOT NULL,
    position        integer     NOT NULL CHECK (position BETWEEN 1 AND 100),
    speaker         text        NOT NULL CHECK (speaker IN ('user', 'assistant')),
    content         text        NOT NULL CHECK (char_length(content) BETWEEN 1 AND 8000),
    results         jsonb       NULL CHECK (results IS NULL
                                   OR (speaker = 'assistant' AND jsonb_typeof(results) = 'array'
                                       AND pg_column_size(results) <= 262144)),
    source_count    integer     NOT NULL DEFAULT 0 CHECK (source_count BETWEEN 0 AND 400),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, position),
    UNIQUE (conversation_id, position, owner_user_id),
    FOREIGN KEY (conversation_id, owner_user_id)
        REFERENCES app.chat_conversations (id, owner_user_id) ON DELETE CASCADE,
    CHECK (speaker = 'assistant' OR (results IS NULL AND source_count = 0))
);

CREATE TABLE app.chat_message_sources (
    conversation_id uuid    NOT NULL,
    position        integer NOT NULL,          -- the message
    owner_user_id   uuid    NOT NULL,
    ordinal         integer NOT NULL CHECK (ordinal BETWEEN 1 AND 400),
    kind            text    NOT NULL CHECK (kind IN ('citation', 'result_row')),
    contract_id     uuid    NOT NULL REFERENCES app.contracts (id) ON DELETE CASCADE,
    page_number     integer NULL CHECK (page_number IS NULL OR page_number >= 1),
    PRIMARY KEY (conversation_id, position, ordinal),
    FOREIGN KEY (conversation_id, position, owner_user_id)
        REFERENCES app.chat_messages (conversation_id, position, owner_user_id) ON DELETE CASCADE,
    CHECK (kind = 'citation' OR page_number IS NULL)
);
```

Notes on the choices:

- `owner_user_id` is copied to every table and tied by a composite foreign key, so the RLS
  predicate needs no join and a child row can never name another owner than its parent.
- `speaker`, not `role`: as in the API model, the column says who spoke and is not an access role.
- `source_count` is the number of source rows the answer was written with. A contract that is
  hard-deleted takes its source rows with it (cascade); the answer then has fewer rows than
  `source_count` and is hidden for good (section 5). Without this count a deleted contract
  would make the answer look fully readable. No hard-delete path for a contract exists today;
  the count makes the design safe when one is added.
- `kind = 'result_row'`: every contract in a row of a `results` event gets a source row too,
  so one check covers the text, the citations and the result rows.
- `results` is the list of the `results` events as sent (fixed keys, see
  `frontend-api-needs.md` §5). 256 kB is above the largest answer the API can send today
  (5 tool calls of at most 50 rows each).
- `message_count` and `expires_at` live on the conversation so the list and the purge read one
  table. The check ties `expires_at` to `last_message_at`; the API cannot set another period.

### 2.2 Indexes

| Index | For |
|---|---|
| `chat_conversations (owner_user_id, last_message_at DESC, id)` | the RLS predicate, the list in its order, the count for the limit, the delete at deactivation |
| `chat_conversations (expires_at)` | the purge |
| `chat_messages (owner_user_id)` | the RLS predicate; the primary key covers the conversation |
| `chat_message_sources (owner_user_id)` | the RLS predicate |
| `chat_message_sources (contract_id)` | the foreign key (cascade of a contract) |

Every foreign key and every RLS column is indexed (rule 13): the composite foreign keys are
covered by the primary keys they start with. Query plans are to be attached to the build PR.

### 2.3 Row level security and grants

`ENABLE` and `FORCE` on the three tables. Policies for `lease_app_rw` only, each with the one
predicate `owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid`:

| Table | SELECT | INSERT | UPDATE | DELETE |
|---|---|---|---|---|
| `chat_conversations` | policy | policy (with check) | policy, columns `message_count`, `last_message_at`, `expires_at` only | policy |
| `chat_messages` | policy | policy (with check) | none (a message never changes) | by cascade only |
| `chat_message_sources` | policy | policy (with check) | none | by cascade only |

Grants to `lease_app_rw`: `SELECT, INSERT, DELETE` on `chat_conversations` plus
`UPDATE (message_count, last_message_at, expires_at)`; `SELECT, INSERT` on the other two.
No grant to any other login. `lease_maint` gets **no** `SELECT`: it calls the definer function
of 2.4. There is no `contract:read_all` branch, no administrator branch and no permission that
widens a policy.

The owner policy alone does not make an answer readable: section 5 applies on top, in the same
transaction, through the contracts' own RLS.

### 2.4 Functions replaced

- `maint.purge_expired()`: also deletes `app.chat_conversations` with `expires_at <= now()`
  (messages and sources by cascade) and adds `chat_conversations` (a count) to its result and
  audit row. It reads no content.
- `authz.update_user(uuid, boolean, uuid[])` (the function that sets `is_active`): when it
  sets a user inactive, it deletes that user's conversations in the same transaction and adds
  `chat_conversations_deleted` (a count) to the audit row. `authz.import_users` is checked at
  build time: if it can deactivate a user, it gets the same lines.

Both are `SECURITY DEFINER` with `search_path = pg_catalog, pg_temp`, as today. The owner role
they run as passes the tables' RLS only where the migration grants it: they delete, they do not
select content.

### 2.5 Snapshot and catalog tests

The schema snapshot gains the three tables. Catalog tests: `FORCE` is on; every policy on
these tables has exactly the owner predicate (the test fails on any other expression); no grant
to a login other than `lease_app_rw`; no `UPDATE` grant on messages or sources.

## 3. Writing — `POST /api/chat`

Two new optional fields in the body; everything else as today.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `save` | boolean | `true` | `false`: the conversation is not written (the stateless chat of today) |
| `conversation_id` | UUID | none | continue this saved conversation; only with `save` true |

Rules:

- `save: true`, no `conversation_id`: a **new** conversation. `messages` must be exactly one
  user message. Its title is that message, spaces collapsed, cut at 80 characters.
- `save: true` with `conversation_id`: `messages` must be exactly one user message. The server
  reads the earlier turns from the stored conversation, after the re-check of section 5, at most
  `chat_history_turns` of them, neutralized as today. The client cannot supply history.
- `save: false`: `conversation_id` is refused (`422`). `messages` may carry earlier turns as
  today.
- `conversation_id` that is not the caller's, or does not exist: `404` (RLS; one answer for both).

Refusals before the model is called, as JSON errors (not events):

| Case | Status | `error.code` |
|---|---|---|
| more than one message with `save` true; `conversation_id` with `save` false | 422 | `validation_error` |
| foreign or unknown `conversation_id` | 404 | `not_found` |
| the caller already has 200 conversations and asks for a new one | 409 | `conversation_limit` |
| the conversation already has 99 or 100 messages (a turn needs two) | 409 | `conversation_full` |

Storing: when the answer is complete (just before `done`), in one transaction of the caller
(`Database.user_transaction`, RLS on): lock the conversation row (or create it), insert the user
message and the answer at the next two positions, insert the source rows, update
`message_count`, `last_message_at` and `expires_at`. The count of the caller's conversations is
taken under an advisory lock on the user, so two parallel first messages cannot pass 200.

`done` gains one key when the turn was stored: `"conversation_id": "<uuid>"`. If storing fails,
the answer was already sent: `done` carries no `conversation_id` and `"saved": false`, the
failure is logged by class only, and the client shows «لم تُحفظ هذه المحادثة».

Nothing of a conversation is written to logs or audit: no title, no question, no answer.

## 4. Reading and deleting

All under `/api/chat/conversations`, session required, permission `contract:read` or
`contract:read_all` as for `POST /chat`. Every lookup is by RLS and by the owner in the query.

### `GET /api/chat/conversations?limit=&cursor=`

The caller's conversations, newest message first. `limit` 1 to 50 (default 20), keyset cursor.

```json
{"items": [{"id": "…", "title": "…", "last_message_at": "…", "expires_at": "…",
            "message_count": 6}],
 "next_cursor": null, "total": 12, "limit": 200}
```

The title is the user's own first question. No answer text, no contract number of an answer.

### `GET /api/chat/conversations/{id}`

```json
{"id": "…", "title": "…", "created_at": "…", "last_message_at": "…", "expires_at": "…",
 "messages": [
   {"position": 1, "role": "user", "content": "…", "created_at": "…"},
   {"position": 2, "role": "assistant", "hidden": false, "content": "…", "created_at": "…",
    "results": [ … as sent … ],
    "citations": [{"contract_id": "…", "contract_number": "…", "city_name": "…", "page": 3}]},
   {"position": 4, "role": "assistant", "hidden": true, "created_at": "…"}
 ]}
```

- A hidden answer has **no** `content`, `results` or `citations` key; the client shows the
  fixed sentence «هذا الرد يستند إلى عقود لم تعد ضمن صلاحياتك».
- `citations` are built now from the contract (number, city name) read under RLS; there is no
  `snippet` (the passage is not stored and not searched again). The chip opens the page as today.
- `404` for a foreign or unknown ID.
- A read that only `contract:read_all` allowed is audited per contract, operation
  `chat_archive`, as `POST /chat` audits its passages.

### `DELETE /api/chat/conversations/{id}` → `204`

Hard delete with its messages and sources. `404` for a foreign or unknown ID. Audit:
`chat.conversation_delete`, the conversation ID and the number of messages; no text.

### `DELETE /api/chat/conversations` → `200 {"deleted": n}`

All of the caller's conversations. Audit: `chat.conversation_delete_all` with the count.

## 5. The access re-check

Applied on `GET …/{id}` and when the server builds the history for the model. One statement
per conversation, in the caller's transaction:

```sql
SELECT m.position, m.source_count,
       count(c.id) AS readable                  -- contracts the caller can read NOW
FROM app.chat_messages m
LEFT JOIN app.chat_message_sources s
       ON s.conversation_id = m.conversation_id AND s.position = m.position
LEFT JOIN app.contracts c ON c.id = s.contract_id   -- under the contracts' RLS
WHERE m.conversation_id = $1 AND m.speaker = 'assistant'
GROUP BY m.position, m.source_count;
```

An answer is shown only when `readable = source_count`. Otherwise it is hidden whole:

- a city grant was removed, the contract moved to another city, was archived (for a caller
  without `contract:archive`), or the caller lost `contract:read`: the contract row is not
  visible, `readable` is lower;
- the contract was deleted: its source rows are gone, `readable` is lower for good;
- access comes back (the grant is given again): the answer is shown again. Nothing was
  deleted by hiding.

A hidden answer and the question before it are not given to the model as history. The user's
own questions are always shown: they are the user's text.

What the re-check does not do, stated plainly: it checks that the contracts are readable, not
that the stored text is still true. A rent that changed since is shown as it was answered; the
message carries its date.

## 6. Threats and controls

| Threat | Control |
|---|---|
| Opening another user's conversation by ID (IDOR) | owner policy with `FORCE`, the owner in the query, `404` for foreign and missing; tests with two users, an administrator and a read-all reader |
| An administrator or operator reading chats through the application | no policy branch, no endpoint, no permission; catalog test on the policies |
| The archive as a way around revoked access | the re-check of section 5 on every read and for the history; `source_count`; no stored passage |
| A client injecting history into a saved conversation | with `save` true the body holds one message; history comes from the database |
| Stored prompt injection in an old turn | history is neutralized as today and limited to `chat_history_turns` |
| Archive text in logs or audit | IDs and counts only; log tests that search for the text |
| Unbounded storage | 200 conversations, 100 messages, 8,000 characters, 256 kB of results; the 90-day purge |
| The purge or the deactivation reading content | definer functions that delete and count |
| Contract content outliving the 90 days | `expires_at` is tied to `last_message_at` by a check; purge; delete by the user |
| The database owner, backups, operators with database access | **not** controlled by RLS; stated in `docs/security/database-security.md`; backups keep a deleted chat up to 30 days |

## 7. Tests (to be written with the build)

- DB: the owner policy for select, insert, update and delete with two users, an administrator,
  a read-all reader, `lease_maint`, `lease_ingest`; a child row with another owner than its
  parent is refused; the purge deletes expired conversations only and returns counts; the
  deactivation deletes the user's conversations and no one else's; cascades; the checks.
- API: a turn is stored only when complete; refused, failed, timed-out and cut requests store
  nothing; `save: false` stores nothing; the limits; `404` for foreign IDs on every route;
  reopening after a city grant is removed hides exactly the affected answers and their
  results; after the contract is archived; after the grant is given back; the history given to
  the model excludes hidden turns; delete one, delete all; the read-all audit; a courtesy turn.
- Logs: no title, question or answer text in logs or audit.
- Catalog and snapshot: section 2.5.

## 8. Differences from the plan, and questions for the Architect

Differences (each is in the text above):

1. `source_count` on the message, and `kind = 'result_row'` source rows. The plan had neither;
   without them a deleted contract or a contract shown only in a result row would escape the
   re-check.
2. The plan filtered `results` rows per contract. Here an answer with any unreadable contract
   is hidden whole, results included, which is decision 4 applied to the whole answer.
3. `speaker` instead of `role` as the column name.
4. Composite foreign keys with the owner, and no `id` column on messages and sources (the
   position is the key).

Questions:

1. **Citations without a snippet on reopening.** Accepted, or should the page's text be searched
   again to rebuild one? Rebuilding needs the question's terms and a read of the passage.
2. **Stale values.** A stored answer shows the values of its day. Is the message date enough, or
   should an answer be marked when a cited contract's terms were confirmed or changed after it?
3. **Archived contracts and administrators.** A holder of `contract:archive` still reads an
   archived contract under RLS, so their answers that cite it stay visible. The plan said
   "archived" hides. Follow RLS (as designed here), or hide for everyone?
4. **Failed storing.** The answer is sent before it is stored. Is `"saved": false` in `done`
   acceptable, or must storing happen before the first event (then a stored turn can exist for
   an answer the user never received)?
5. **Rollout.** The current frontend sends earlier turns in `messages`. With `save` true by
   default that body is refused with `422`. Proposed: the backend and the frontend change go
   out together; until then the frontend is not affected because nothing is deployed outside
   development. Or should a body with earlier turns and no `save` field be treated as
   `save: false` for one release?
6. **A question whose answer is hidden.** Shown (it is the user's text, as decided for the
   title), but it can name a contract number the user typed. Accepted?
7. **Deleting at deactivation** is done in `authz.update_user`. A user who is deactivated and
   activated again starts with no history. Confirmed as intended by decision 5?
8. **The courtesy turns** are stored and count toward the 100 messages. Accepted?
