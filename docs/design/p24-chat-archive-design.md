# P-24 — Chat archive: exact contract and migration design

Status: **built on `feat/chat-archive` (2026-12-30)**, approved by the Architect on 2026-12-30
with five corrections, written in below. Two points differ from this design as built; both are
in section 8 ("As built"). Written 2026-12-29 against OPEN-29 as decided on
2026-12-23 and the plan in [p22-p24-plan.md](p22-p24-plan.md) (section "P-24 — Chat archive").
Section 8 lists the differences from the plan, the corrections of the review and the answers to
the questions. **The exact API contract for the frontend is section 9.**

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
the text, for an answer its `results` events, one row per contract the answer shows, and the
**access scope** the answer was computed over (the caller's cities at that moment, or "all").

- The answer text is the text **sent to the user after grounding**. Raw model output, dropped
  sentences, the prompt, tool arguments and tool outputs are never stored.
- The cited passage text and the snippet are **not** stored. A citation is stored as contract
  and page only.
- A request that is refused, rate limited, failed, timed out or cut by the client stores
  nothing: not the question either.
- A courtesy answer (`lease_rag.chat.courtesy`) **inside** a saved conversation is stored like
  any answer; it has no source and no scope. A courtesy that would be the **first** turn starts
  no conversation and stores nothing, so a title is always a real question.
- A request without `save: true` is never written, in no table.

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
    -- The access scope the answer was computed over (section 5.2).
    scope           text        NOT NULL DEFAULT 'none' CHECK (scope IN ('none', 'cities', 'all')),
    scope_city_count integer    NOT NULL DEFAULT 0 CHECK (scope_city_count BETWEEN 0 AND 1000),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, position),
    UNIQUE (conversation_id, position, owner_user_id),
    FOREIGN KEY (conversation_id, owner_user_id)
        REFERENCES app.chat_conversations (id, owner_user_id) ON DELETE CASCADE,
    CHECK (speaker = 'assistant'
           OR (results IS NULL AND source_count = 0 AND scope = 'none')),
    CHECK (scope = 'cities' OR scope_city_count = 0),
    -- An answer with a source or a result always has a scope.
    CHECK (scope <> 'none' OR (source_count = 0 AND results IS NULL))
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

CREATE TABLE app.chat_message_scope_cities (
    conversation_id uuid    NOT NULL,
    position        integer NOT NULL,          -- the message
    owner_user_id   uuid    NOT NULL,
    city_id         uuid    NOT NULL REFERENCES app.cities (id) ON DELETE CASCADE,
    PRIMARY KEY (conversation_id, position, city_id),
    FOREIGN KEY (conversation_id, position, owner_user_id)
        REFERENCES app.chat_messages (conversation_id, position, owner_user_id) ON DELETE CASCADE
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
- `scope` and `app.chat_message_scope_cities` (correction a): a count, a sum, an average or a
  list cut at its limit depends on contracts that are in no shown row, so no source row covers
  them. Every answer for which a tool or the search ran stores what it was computed over:
  `'all'` for a caller who read everything (`contract:read_all`), else `'cities'` with one row
  per city the caller could read at that moment. The city that holds contracts waiting for a
  city (the fixed ID of migration 0006) is one of these rows for a caller who saw it through
  `contract:assign_city`. **Both ends of the answer count** (Architect's review of the build,
  2026-12-30): what the caller could read is taken in the request's first transaction and again
  when the answer is stored, and the union is written. `contract:read_all` held at either end
  gives `'all'`. A city taken away while the answer ran is therefore in the scope, and the old
  total is hidden. Not covered: a city both given and taken away between the two moments. `'none'` is only for an answer no tool ran for: a courtesy, the
  out-of-scope sentence, the no-payment-schedule sentence. `scope_city_count` plays the part
  of `source_count`: a city that is deleted takes its rows with it and the answer stays hidden.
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
| `chat_message_scope_cities (owner_user_id)` | the RLS predicate |
| `chat_message_scope_cities (city_id)` | the foreign key (cascade of a city) |

Every foreign key and every RLS column is indexed (rule 13): the composite foreign keys are
covered by the primary keys they start with.

**Query plans (2026-12-30).** `EXPLAIN (ANALYZE, BUFFERS)` of the module's own statements, as
`lease_app` with the context of a user of two cities (the purge as `lease_maint_definer`, rolled
back), PostgreSQL 17.12, a throwaway database at the design's limits: 66 users with 200
conversations each (13,200), 269,280 messages, 673,200 source rows, 269,280 scope rows, 1,000
contracts; one conversation of each user is full (100 messages, 50 answers of 5 sources).

| Statement | How the archive tables are reached | Time |
|---|---|---|
| List, first page | index scan on `chat_conversations_owner_recent_idx`, 22 rows read for 21; a small sort for `id` within one time | 0.2 ms |
| Count for the limit | bitmap scan on the same index | 0.8 ms |
| Read of a full conversation with the re-check | `chat_messages_owner_key`; per answer the primary keys of the source and scope rows and `contracts_id_city_archived_key` | 9.3 ms (15.5 ms planning) |
| Its citations | bitmap of `chat_message_sources_pkey` and `chat_message_sources_owner_idx` | 1.5 ms (5.2 ms planning) |
| Purge of 206 expired conversations | bitmap scan on `chat_conversations_expires_idx`; the cascades by the children's primary keys | 112 ms |

No sequential scan of an archive table. Two notes: PostgreSQL evaluates the re-check three times
an answer (once for each `CASE` that reads `visible`); at 9 ms for the largest conversation this
is left as it is. The times are of one laptop with other work running.

### 2.3 Row level security and grants

`ENABLE` and `FORCE` on the four tables. Policies for `lease_app_rw`, each with the one
predicate `owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid`:

| Table | SELECT | INSERT | UPDATE | DELETE |
|---|---|---|---|---|
| `chat_conversations` | policy | policy (with check) | policy, columns `message_count`, `last_message_at`, `expires_at` only | policy |
| `chat_messages` | policy | policy (with check) | none (a message never changes) | by cascade only |
| `chat_message_sources` | policy | policy (with check) | none | by cascade only |
| `chat_message_scope_cities` | policy | policy (with check) | none | by cascade only |

Grants to `lease_app_rw`: `SELECT, INSERT, DELETE` on `chat_conversations` plus
`UPDATE (message_count, last_message_at, expires_at)`; `SELECT, INSERT` on the other three.
No grant to any login. `lease_maint` gets **no** `SELECT`: it calls the definer function
of 2.4. There is no `contract:read_all` branch, no administrator branch and no permission that
widens a policy.

The two definer roles (correction e) get, on `chat_conversations` only, the columns they
filter by and the right to delete; never `content`, `title` or `results`, and nothing on the
other three tables (their rows go by cascade, which PostgreSQL runs without the caller's
privileges and without row security):

| Role | Grant | Policies (`FOR SELECT` and `FOR DELETE`) |
|---|---|---|
| `lease_maint_definer` (`maint.purge_expired`) | `SELECT (id, expires_at)`, `DELETE` | `expires_at <= now()` and the caller is a member of `lease_maint_x` |
| `lease_authz_definer` (`authz.update_user`, `authz.import_users`) | `SELECT (id, owner_user_id)`, `DELETE` | the owner is an inactive user and the caller is a member of `lease_app_rw` |

So the purge can see and delete expired conversations only, and the deactivation only the
conversations of a user who is inactive (the function sets the user inactive first, then
deletes). Both count with `GET DIAGNOSTICS`, without `RETURNING`.

The owner policy alone does not make an answer readable: section 5 applies on top, in the same
transaction, through the contracts' own RLS.

### 2.4 Functions replaced

- `maint.purge_expired()`: also deletes `app.chat_conversations` with `expires_at <= now()`
  (messages and sources by cascade) and adds `chat_conversations` (a count) to its result and
  audit row. It reads no content.
- **As built: a trigger instead of a changed `authz.update_user`.**
  `users_deactivation_drops_chats` on `app.users` (after an update of `is_active` from true to
  false) runs `authz._drop_chats_of_deactivated_user()`: it deletes that user's conversations
  in the same transaction and writes one audit row `chat.conversations_delete`
  (`user_deactivated`, the user, `{"conversations": n}`) when it deleted any. So every way of
  deactivating a user reaches it, not only the function of today, and the 100 lines of
  `authz.update_user` are not restated. `authz.import_users` does not deactivate.

Both are `SECURITY DEFINER` with `search_path = pg_catalog, pg_temp`, as today, and run with
the column grants and policies of 2.3: they delete and count, they cannot select content.
- The trigger takes the advisory lock (5038, user) that storing a turn takes before it checks that
  the user is active. So a turn stored at the same moment is deleted, or not stored (review of #96).

### 2.5 Snapshot and catalog tests

The schema snapshot gains the four tables. Catalog tests: `FORCE` is on; every policy for
`lease_app_rw` on these tables has exactly the owner predicate (the test fails on any other
expression); the only other policies are the four of the two definer roles, with exactly the
expressions of 2.3; no role other than `lease_app_rw` holds a privilege on `content`, `title`
or `results`; no `UPDATE` grant on messages, sources or scope cities.

## 3. Writing — `POST /api/chat`

Two new optional fields in the body; everything else as today.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `save` | boolean | `false` | `true`: the turn is written to a saved conversation. Missing or `false`: nothing is written, exactly the chat of today (correction b) |
| `conversation_id` | UUID | none | continue this saved conversation; only with `save: true` |

OPEN-29's "on by default" is the frontend's default: it sends `"save": true` unless the user
chose «لا تحفظ هذه المحادثة». A client that knows nothing of the archive is not affected.

Rules:

- `save: true`, no `conversation_id`: a **new** conversation. `messages` must be exactly one
  user message. Its title is that message, spaces collapsed, cut at 80 characters.
- `save: true` with `conversation_id`: `messages` must be exactly one user message. The server
  reads the earlier turns from the stored conversation, after the re-check of section 5, at most
  `chat_history_turns` of them, neutralized as today. The client cannot supply history.
- `save` missing or `false`: `conversation_id` is refused (`422`). `messages` may carry earlier
  turns as today.
- `conversation_id` that is not the caller's, or does not exist: `404` (RLS; one answer for both).
- A courtesy (`lease_rag.chat.courtesy`) with `save: true` and no `conversation_id` starts no
  conversation (correction c): the answer is sent, nothing is stored, and `done` carries neither
  `conversation_id` nor `saved`. With a `conversation_id` it is stored as a turn of it. Whether
  a short reply is a courtesy is decided against the stored previous answer, as today against
  the previous turn of the body.

Refusals before the model is called, as JSON errors (not events):

| Case | Status | `error.code` |
|---|---|---|
| more than one message with `save: true`; `conversation_id` without `save: true` | 422 | `validation_error` |
| foreign or unknown `conversation_id` | 404 | `not_found` |
| the caller already has 200 conversations and asks for a new one | 409 | `conversation_limit` |
| the conversation already has 99 or 100 messages (a turn needs two) | 409 | `conversation_full` |

Storing: when the answer is complete (just before `done`), in one transaction of the caller
(`Database.user_transaction`, RLS on):

1. take an advisory transaction lock on the caller (so the caller's turns are stored one after
   another);
2. a new conversation: count the caller's conversations; at 200 store nothing. Else insert it;
3. a continued conversation: `SELECT … FOR UPDATE` its row. No row (it was deleted while the
   answer ran): store nothing, it is **never created again**. `message_count + 2 > 100`: store
   nothing;
4. insert the question at `message_count + 1` and the answer at `message_count + 2`, then the
   source rows and the scope rows, then update `message_count`, `last_message_at`, `expires_at`.

Parallel turns (correction d): because of the lock and step 4, a question and its answer always
take two adjacent positions, and two turns of one conversation are ordered by the moment their
answers were completed, not by the moment they were asked. A limit reached by a parallel turn
after the checks before the model gives `saved: false`, never an error status.

`done` after a `save: true` request:

| Outcome | Keys added to `done` |
|---|---|
| stored | `"conversation_id": "<uuid>"`, `"saved": true` |
| not stored (steps 2 and 3, or a failure while storing) | `"saved": false`, no `conversation_id` |
| a courtesy that starts no conversation | neither key |

When `saved` is `false` the answer was already sent; the failure is logged by class only, and
the client shows «لم تُحفظ هذه المحادثة». A request without `save: true` gets `done` as today.

Nothing of a conversation is written to logs or audit: no title, no question, no answer.

## 4. Reading and deleting

All under `/api/chat/conversations`, session required, permission `contract:read` or
`contract:read_all` as for `POST /chat`. Every lookup is by RLS and by the owner in the query.

### `GET /api/chat/conversations?limit=&cursor=`

The caller's conversations, newest message first. `limit` 1 to 50 (default 20), keyset cursor.

```json
{"items": [{"id": "…", "title": "…", "last_message_at": "…", "expires_at": "…",
            "message_count": 6}],
 "next_cursor": null, "total": 12, "max_conversations": 200}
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
- Every shown answer carries `created_at`. The client shows beside a reopened answer
  «القيم كما كانت في تاريخ الرد» with that date: the values are those of the day of the answer.
- `404` for a foreign or unknown ID.
- A read that only `contract:read_all` allowed is audited per contract, operation
  `chat_archive`, as `POST /chat` audits its passages.

### `DELETE /api/chat/conversations/{id}` → `204`

Hard delete with its messages and sources. `404` for a foreign or unknown ID. Audit:
`chat.conversation_delete`, the conversation ID and the number of messages; no text.

### `DELETE /api/chat/conversations` → `200 {"deleted": n}`

All of the caller's conversations. Audit: `chat.conversation_delete_all` with the count.

## 5. The access re-check

Applied on `GET …/{id}` and when the server builds the history for the model, in the caller's
transaction. An answer is shown only when **both** checks pass; otherwise it is hidden whole.

### 5.1 The contracts the answer shows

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

Passes when `readable = source_count`. It fails when:

- a city grant was removed, the contract moved to another city, was archived (for a caller
  without `contract:archive`; the re-check follows RLS), or the caller lost `contract:read`:
  the contract row is not visible, `readable` is lower;
- the contract was deleted: its source rows are gone, `readable` is lower for good.

**Earlier answers count too (review of #96).** The model gets earlier answers as history and may
repeat a name from one of them. An answer computed with a tool therefore also stores the contracts
of the earlier answers it was given, as `result_row`, so the client sees no extra citation. At most
150 contracts are carried: an earlier answer that would pass this is not given to the model.
Continuing a conversation is audited like reading it (`contract.read`, `chat_archive`) for contracts
that only `contract:read_all` shows.

### 5.2 The scope the answer was computed over (correction a)

A total, a count or a list cut at its limit says something about every contract the caller
could read then, also those in no shown row. So the answer is shown only while the caller still
holds the whole scope:

| `scope` | Passes when |
|---|---|
| `none` | always (no tool ran: nothing was computed) |
| `all` | the caller holds `contract:read_all` now |
| `cities` | the caller holds `contract:read_all` now, **or** holds every stored city now and the number of stored city rows still equals `scope_city_count` |

"Holds a city now" is what the contracts' RLS reads: a row in `app.user_cities` for an active
user, and for the city of contracts waiting for a city the permission `contract:assign_city`.
The check is one statement over `chat_message_scope_cities`, `app.user_cities` and the caller's
permissions, in the same transaction as 5.1.

Consequences, intended:

- A city taken away hides every old answer computed while the caller held it, **also an answer
  whose shown rows are all in another city**, a zero result («لا توجد عقود») and an answer whose
  text states a number.
- A caller who answered as a read-all reader and lost the permission sees those answers hidden,
  even when all cities are granted one by one: "all" covered contracts without a city too.
- A city given later does not hide anything: the old answer was computed over less.
- Access comes back (the grant is given again): the answer is shown again. Nothing was deleted
  by hiding.

A hidden answer and the question before it are not given to the model as history. The user's
own questions are always shown: they are the user's text.

What the re-check does not do, stated plainly: it checks access, not that the stored text is
still true. A rent that changed since, or a total that included a contract which later moved to
another city, is shown as it was answered; the message carries its date and the client says so
(section 4).

## 6. Threats and controls

| Threat | Control |
|---|---|
| Opening another user's conversation by ID (IDOR) | owner policy with `FORCE`, the owner in the query, `404` for foreign and missing; tests with two users, an administrator and a read-all reader |
| An administrator or operator reading chats through the application | no policy branch, no endpoint, no permission; catalog test on the policies |
| The archive as a way around revoked access | the re-check of section 5 on every read and for the history: the contracts shown (`source_count`) and the scope computed over (`scope`, `scope_city_count`); no stored passage |
| A client injecting history into a saved conversation | with `save` true the body holds one message; history comes from the database |
| Stored prompt injection in an old turn | history is neutralized as today and limited to `chat_history_turns` |
| Archive text in logs or audit | IDs and counts only; log tests that search for the text |
| Unbounded storage | 200 conversations, 100 messages, 8,000 characters, 256 kB of results; the 90-day purge |
| The purge or the deactivation reading content | definer roles hold `SELECT` on the filter columns only and policies limited to expired rows or inactive owners; catalog test |
| A conversation coming back after its owner deleted it | a turn that completes after the delete stores nothing (`saved: false`) |
| Contract content outliving the 90 days | `expires_at` is tied to `last_message_at` by a check; purge; delete by the user |
| The database owner, backups, operators with database access | **not** controlled by RLS; stated in `docs/security/database-security.md`; backups keep a deleted chat up to 30 days |

## 7. Tests (to be written with the build)

- DB: the owner policy for select, insert, update and delete with two users, an administrator,
  a read-all reader, `lease_maint`, `lease_ingest`; a child row with another owner than its
  parent is refused; the purge deletes expired conversations only and returns counts; the
  deactivation deletes the user's conversations and no one else's; cascades; the checks; the
  definer roles cannot select `content`, `title` or `results`, the purge role cannot delete a
  conversation that has not expired, the authz role cannot delete an active user's.
- API: a turn is stored only when complete; refused, failed, timed-out and cut requests store
  nothing; `save: false` stores nothing; the limits; `404` for foreign IDs on every route;
  reopening after a city grant is removed hides exactly the affected answers and their
  results; after the contract is archived; after the grant is given back; the history given to
  the model excludes hidden turns; delete one, delete all; the read-all audit.
- Scope (correction a): **a city taken away hides an old total although all of its shown rows
  are in another city**; the same for a count, a zero result and a list; a read-all answer is
  hidden after the permission is lost and shown again when it returns; a city given later hides
  nothing; a courtesy and the out-of-scope sentence have scope `none` and stay shown.
- Save (b, c): a body without `save` stores nothing and answers as today; a first-turn courtesy
  stores nothing and `done` has neither key; a courtesy inside a conversation is stored.
- Parallel (d): two turns of one conversation completed in the other order than asked take
  adjacent pairs in completion order; a conversation deleted while an answer runs is not
  created again and `done` says `saved: false`; the 100th message and the 200th conversation
  reached in parallel give `saved: false` and status 200.
- Rights that change while an answer runs: a city taken away, a city given, `contract:read_all`
  lost or gained are all in the stored scope; for a user deactivated meanwhile nothing is stored.
- Logs: no title, question or answer text in logs or audit.
- Catalog and snapshot: section 2.5.

## 8. Differences from the plan, corrections and answers

Differences from the plan (each is in the text above):

1. `source_count` on the message, and `kind = 'result_row'` source rows. The plan had neither;
   without them a deleted contract or a contract shown only in a result row would escape the
   re-check.
2. The plan filtered `results` rows per contract. Here an answer with any unreadable contract
   is hidden whole, results included, which is decision 4 applied to the whole answer.
3. `speaker` instead of `role` as the column name.
4. Composite foreign keys with the owner, and no `id` column on messages and sources (the
   position is the key).

Corrections of the Architect's review (2026-12-30), all written in above:

| | Correction | Where |
|---|---|---|
| a | Totals escaped the re-check: every tool answer stores its access scope and is shown only while the caller holds all of it | 2.1, 5.2, 7 |
| b | A missing `save` means not saved, exactly today's behaviour; the frontend sends `"save": true` by default | 3, 9 |
| c | A courtesy with no conversation yet starts none; inside a conversation it is stored | 1, 3 |
| d | Parallel turns: adjacent positions, ordered by completion; a deleted conversation is never created again; a limit reached in parallel gives `saved: false` | 3 |
| e | The definer functions get `SELECT` on the columns they filter by only | 2.3, 2.4 |

As built (2026-12-30), two differences from the text reviewed:

1. Deactivation deletes through a trigger on `app.users`, not through lines added to
   `authz.update_user` (section 2.4). Same effect and audit; it also covers a future path.
2. The runtime role holds `DELETE` on `app.chat_conversations`. Until now no login role could
   delete anything directly (test T47 said so); the owner's delete of their own conversation
   is the one exception, limited by row level security to the caller's rows. T47 pins it.

Answers to the questions of the first version:

1. Citations on reopening have no snippet. Accepted.
2. Stale values: the date is enough; the client shows «القيم كما كانت في تاريخ الرد».
3. Archived contracts: follow RLS (a holder of `contract:archive` keeps seeing the answer).
4. Storing after the answer was sent, with `"saved": false` on failure. Accepted.
5. Rollout: solved by correction b.
6. The question of a hidden answer is shown. Accepted.
7. Deleting at deactivation; a user activated again starts with no history. Confirmed.
8. Courtesy turns are stored and counted, with correction c.

## 9. The exact contract for the frontend

Everything under `/api`, session cookie and the CSRF rules as for the rest of the API.

### 9.1 `POST /api/chat`

Request body, saved chat:

```json
{"messages": [{"role": "user", "content": "…"}], "save": true}
{"messages": [{"role": "user", "content": "…"}], "save": true, "conversation_id": "<uuid>"}
```

Request body, «لا تحفظ هذه المحادثة» (and every client of today): no `save` key, or
`"save": false`; `messages` carries the earlier turns as today; no `conversation_id`.

With `save: true` the client sends **one** message, the new question. It keeps showing the
earlier turns itself, but does not send them.

Events: unchanged (`delta`, `citations`, `results`, `done`, `error`). `done` after
`save: true`:

```json
{"request_id": "…", "ungrounded_numbers": 0, "conversation_id": "<uuid>", "saved": true}
{"request_id": "…", "ungrounded_numbers": 0, "saved": false}
{"request_id": "…", "ungrounded_numbers": 0}
```

- First form: stored. Use `conversation_id` for the next question.
- Second form: not stored; show «لم تُحفظ هذه المحادثة». If the client held a
  `conversation_id`, that conversation may be gone or full: start a new one for the next
  question.
- Third form: a greeting or thanks before any question; nothing was stored and nothing is
  wrong. Keep sending `save: true` without a `conversation_id`.
- After an `error` event nothing was stored.

Errors before any event:

| Status | `error.code` | When | Client |
|---|---|---|---|
| 422 | `validation_error` | more than one message with `save: true`; `conversation_id` without `save: true`; a malformed ID | a client bug |
| 404 | `not_found` | the conversation is not the caller's or does not exist | drop the ID, start a new conversation |
| 409 | `conversation_limit` | 200 conversations and a new one is asked for | «بلغت الحد الأقصى للمحادثات المحفوظة. احذف محادثة أو لا تحفظ هذه المحادثة» |
| 409 | `conversation_full` | the conversation has 99 or 100 messages | «اكتملت هذه المحادثة. ابدأ محادثة جديدة» |

All other errors as today (401, 403, 429, 503).

### 9.2 `GET /api/chat/conversations?limit=20&cursor=…`

`limit` 1 to 50, default 20. Newest message first.

```json
{"items": [{"id": "<uuid>", "title": "…", "last_message_at": "2026-12-30T09:00:00Z",
            "expires_at": "2027-03-30T09:00:00Z", "message_count": 6}],
 "next_cursor": null, "total": 12, "max_conversations": 200}
```

### 9.3 `GET /api/chat/conversations/{id}`

```json
{"id": "<uuid>", "title": "…", "created_at": "…", "last_message_at": "…", "expires_at": "…",
 "message_count": 4, "max_messages": 100,
 "messages": [
   {"position": 1, "role": "user", "content": "…", "created_at": "…"},
   {"position": 2, "role": "assistant", "hidden": false, "content": "…", "created_at": "…",
    "results": [ … the results events as sent … ],
    "citations": [{"contract_id": "<uuid>", "contract_number": "…", "city_name": "…", "page": 3}]},
   {"position": 3, "role": "user", "content": "…", "created_at": "…"},
   {"position": 4, "role": "assistant", "hidden": true, "created_at": "…"}
 ]}
```

- `hidden: true`: no `content`, `results` or `citations` key. Show
  «هذا الرد يستند إلى عقود لم تعد ضمن صلاحياتك».
- `hidden: false`: `results` and `citations` are always present (possibly empty lists).
  A citation has no `snippet`; `page` may be `null`. Show beside the answer
  «القيم كما كانت في تاريخ الرد» with the date of `created_at`.
- `404` `not_found` for a foreign or unknown ID.

### 9.4 Deleting

- `DELETE /api/chat/conversations/{id}` → `204`; `404` for a foreign or unknown ID.
- `DELETE /api/chat/conversations` → `200 {"deleted": 3}`.
