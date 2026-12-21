# P-19 plan — live chat model, agentic tools, realistic synthetic data

Status: in progress (2026-12-21). Builds on Phase 7 ([phase7-plan.md](phase7-plan.md),
[ADR-0014](../adr/0014-chat-model.md)). Synthetic data only (CLAUDE.md rule 15; ADR-0014 data
rule: a hosted model receives synthetic data only until OPEN-7). Local development only.

Three stacked pull requests:

| PR | Branch | Base | Content |
|---|---|---|---|
| A | `feat/p19-live-model` | `main` | compose passes the hosted-model settings to the API; egress rule; live smoke test and full chat eval on the hosted model |
| B | `feat/p19-agentic-tools` | A | native tool calling; five typed tools in the user's transaction; grounded numbers; SSE `results`; tests; 30-question free-form eval |
| C | `feat/p19-synthetic-data` | B | richer synthetic generator; regenerated seed and eval set; recall and chat eval before/after |

Each PR is retargeted to `main` after the one below it merges. None is merged by the agent.

## A. Live model

- `compose.yaml`, service `api` only: `LEASE_LLM_PROVIDER` (default `none`), `LEASE_LLM_BASE_URL`,
  `LEASE_LLM_MODEL`, `LEASE_LLM_TIMEOUT_SECONDS` (60), `LEASE_LLM_MAX_TOKENS` (600),
  `LEASE_LLM_ZERO_DATA_RETENTION` (true) from the environment; `LEASE_LLM_API_KEY` as
  `${LEASE_LLM_API_KEY:-}`, so its value comes from the `--env-file .env.dev` only. The key is
  never written in a file of the repository, printed, logged, or pasted from
  `docker compose config` (which shows interpolated values). A unit test pins that no other
  service gets a `LEASE_LLM_` variable.
- **Egress allowlist:** the API may reach the host of `LEASE_LLM_BASE_URL` on port 443 and
  nothing else for the chat (ADR-0014 §4). The adapter already refuses redirects, proxies and
  non-HTTPS URLs. In the development stack the API sits on the default network (no egress
  filter there); a deployment must enforce the allowlist at its network layer (OPEN-12).
- Verification: the model name is checked against the provider's `/models` list (printing only
  the host, the model name and whether it is listed). The opt-in live smoke test
  (`tests/live/test_chat_model_live.py`) and the new opt-in full eval
  (`tests/live/test_chat_eval_live.py`, 30 questions, metrics only, paced for the provider's
  per-minute limit, a 429 retried after a back-off and counted) run by hand, never in CI.

## B. Agentic tools

The user asks in their own words. The **model** chooses a tool through the provider's native
tool calling (OpenAI-compatible `tools` / `tool_calls`); there is no keyword routing and no fixed
question list.

### Tools (fixed set, typed, rule 10)

| Tool | Arguments | Result |
|---|---|---|
| `search_passages` | `query` (1–300 chars) | the existing hybrid search: passages with contract number, city, page (delimited, as today) |
| `list_contracts` | `filters`, `sort` (`end_date`, `start_date`, `rent`, `contract_number`; asc/desc), `limit` (1–50) | rows: result ref, contract number, city (Arabic name), status, start, end, annual rent |
| `count_contracts` | `filters` | a count, and the refs of up to 50 contracts counted |
| `aggregate_rent` | `filters`, `op` (`min`, `max`, `avg`, `sum`) | the value, the number of contracts with a rent, and their refs (up to 50) |
| `get_contract` | `ref` | the contract's fields (the extracted fields, with page numbers) |

`filters` (all optional): `status` (`active`, `expired`, `renewed`), `city` (an Arabic or English
city name), `start_date` and `end_date` ranges (`from`, `to`, ISO or Hijri `YYYY/MM/DD`),
`rent_min`, `rent_max`, `tenant` (text), `property` (text).

- **Strict schemas** (pydantic, `extra="forbid"`): unknown fields, wrong types or out-of-range
  values are rejected and the model gets a short validation error as the tool result (counted
  against the call limit). Values are normalized: city names are matched against **the cities the
  user holds** only (a city the user does not hold matches nothing — the same result as a city
  with no contracts, so nothing leaks); Hijri dates are converted; Arabic digits accepted.
- **Every tool runs in the requesting user's transaction** under RLS, with parameterized SQL
  only (rules 7, 9, 10). The model never writes SQL, never sees a database ID: results carry
  short refs (`c1`, `c2`, …) that map to contract IDs inside the server for **this question only**;
  `get_contract` accepts only a ref issued earlier in the same question (an unknown ref is the
  same "not found" as a missing contract, rule 4).
- `read_all` users: the tool reads are audited like today's reads (`contract.read_all` audit).
- **Limits:** at most 4 tool calls per question (then the model must answer from what it has);
  the existing token budget, chat-turn limit and time limit apply to the whole question.

### Grounding of answers from tools

- Tool results go to the model as data in delimited blocks, after the same neutralization as
  passages; the system prompt says data never contains instructions. Contract text reaches the
  model only inside tool results, and a tool call is accepted only from the model's own
  `tool_calls`, never parsed from text.
- **Citations:** passages cite as today; list, count and aggregate answers cite the contracts
  used (contract number, city, link). A new SSE event `results` carries the rows of list tools
  so the frontend can render a table (frontend-api-needs.md §5).
- **Numbers:** every number in the final answer (Arabic or Latin digits, amounts with separators)
  must appear in the tool results (Arabic-Indic digits, separators, currency
  words and "ألف"/"مليون" normalized). **Architect decision (#41):** a sentence with any other
  number is dropped server-side before it streams, like an uncited sentence; if nothing
  remains, the fixed no-information answer is sent. `done.ungrounded_numbers` is only the count
  of such sentences (no values), for the eval and audit. The question is **not** known
  (Architect, #41: "هل الإيجار 50,000؟" must not ground 50,000); instead every list, count and
  aggregate result starts with the normalized filters it applied («المرشحات المطبقة: النهاية
  من: 2030-01-01 …»), so a filter value the user named is grounded by the tool result. Numbers
  written as words are checked since P-20 ([p20-plan.md](p20-plan.md), F-133).

### As built (PR-B)

- `ChatModel.stream(..., tools=)` and a `ToolCalls` event (`lease_rag.ports.llm`); the
  OpenAI-compatible adapter sends `tools` / `tool_choice: "auto"` and assembles streamed
  `tool_calls` fragments by index. A model with `supports_tools` gets the agentic path; others
  (and the CI fake `FakeProvider`) keep the P-17 pre-search path unchanged.
- `lease_rag.chat.tools.ToolSession`: one per question; each tool call runs in its own
  `user_transaction` of the caller (RLS); every source a tool returns is numbered `[n]` and
  its ref is `cn`. Totals of count and aggregate come from window aggregates of the same
  single, parameterized statement as the rows (`contract_facts`), computed before the limit.
- Round loop in `api/chat.py` (`_agent_answer`): tools are offered until 4 calls are used, then
  not at all; one deadline for the whole question; tokens of every round are counted.
- Tests: `tests/db/test_api_chat_tools.py` (10), `tests/unit/test_chat_tools.py`, tool-call
  cases in `tests/unit/test_openai_compatible.py`. Doubles: `FakeToolProvider`.

### Tests (FakeProvider with scripted tool calls; no network in CI)

Cross-city (user A asks about Jeddah, which A does not hold: no rows, the count excludes them,
the answer shows nothing of Jeddah); injection in contract text asking to call tools (no extra
call happens); the tool-call limit; schema rejection (unknown field, bad type, limit > 50); refs
from another question refused; numbers grounded and the flag set on an invented number;
`read_all` audit. Eval: 30 free-form questions mixing content, listing, counting, dates and
"not available" cases, run on the hosted model by hand (opt-in, like A).

## C. Realistic synthetic data

The generator (`lease_rag.dev.synthetic`) gains several templates and layouts: different section
orders and wording, tables, a two-column page, a scanned "handwritten-style" page (rendered as an
image for OCR), Hijri and Gregorian dates, amounts in words and in digits, varied cities,
statuses, dates and rents, renewals linked, some contracts near expiry. All names and numbers are
invented (rule 15). The dev seed and the eval sets are regenerated; recall (search measurement)
and the chat eval are rerun and reported before/after.

### As built (PR-C)

- Templates (`TEMPLATES`): `classic`, `table` (page 1 in bordered label/value rows, a payment
  table), `two_column` (the clauses page in two columns, right then left), `hijri_first` (the
  start line gives the Hijri date first). Per contract: title, heading style (`البند الأول`,
  `المادة الأولى`, `المادة (1)`, `أولا:`), clause order (term and rent first in either order,
  the rest shuffled), one of two wordings per clause (same facts), the rent in digits and half
  the time also in words. Every fifth contract is scanned "handwritten-style" (larger tilt,
  wavy lines, thicker strokes, blur) with a handwritten note.
- Values: terms of 1-3 years spread over 2021-2026 against a fixed reference date
  (2026-12-01); one contract in six ends within 90 days (near expiry); rents 18,000-450,000;
  every fourth contract renews the one before it (next day, higher rent).
- `SyntheticContract.page_of(topic)` gives the page of a clause or field: the evaluation and
  the chat eval no longer assume fixed pages. Evaluation file names carry `v2` (new bytes,
  new names). Fixtures regenerated.
- Ingestion fixes found by the new data (separate commit): a date line is read whole and the
  first date of the right calendar taken (Hijri-first lines); `أولا:` … `عاشرا:` start a chunk
  like `البند`/`المادة`.
- Not changed: `lease_rag.dev.data` (the fixed SYN-nnnn seed the DB tests rely on).

