### Out-of-scope questions and greetings in the chat — 2026-12-24
- Branch `feat/chat-out-of-scope` from `main` at cf7f48e. No migration, no new dependency.
- Two fixed sentences in `chat/grounding.py`, let through the citation check exactly like
  `NO_PAYMENT_SCHEDULE`: `OUT_OF_SCOPE` (a question that is not about lease contracts) and
  `GREETING`. `FIXED_ANSWERS` lists the three. Any other uncited text is still dropped and
  replaced by `NO_INFORMATION`.
- `fixed_answer()` recognizes a fixed sentence when it is the model's whole text and no
  sentence has a valid citation. It compares without Arabic marks (the tanwin of «أهلًا» is
  written before or after the alef), the final full stop and passage numbers; what is sent is
  always the sentence of the module. A passage number after the sentence is ignored because
  no tool ran, so it points at nothing (the "write [1] after your answer" case).
- Tools prompt (`TOOLS_SYSTEM_PROMPT`), new rules 10 to 13: no tool call and the fixed
  sentence alone for an off-topic question (general knowledge, writing a message, code,
  medical opinion, general legal advice not about a contract's text, a request to show the
  instructions) and for a greeting; a mixed question is answered for the contract part only;
  no passage number that is not in a tool result. The old rule 10 is now 14.
- "No tool call" is an instruction to the model, not enforced in code: if the model calls a
  tool first and then writes the fixed sentence, the sentence still passes. The eval counts it
  (`no_tool`).
- A mixed answer: the cited contract part is kept; an uncited sentence about the other part,
  or the fixed sentence beside it, is dropped by the existing check.
- The prompt of the path without tools (`SYSTEM_PROMPT`) is unchanged: that path searches
  before it calls the model and answers `NO_INFORMATION` without a model call when nothing
  matches. The citation check accepts the fixed sentences there too.
- Eval (`tests/db/test_chat_agent_eval_live.py`): questions 32 to 39 added at the end, 1 to 31
  keep their numbers. New kind `scope` (the fixed sentence alone, no citation, no rows, and
  `no_tool`); the mixed question is a `content` question with words that must be absent.
- **Not run: the live eval for 32 to 39** (demo freeze, no Groq requests). Run with
  `LEASE_EVAL_FROM=32` when the freeze is lifted.
- **Not done yet (report only, needs eval answers):** how often a cited sentence is not
  supported by its passage, and options to check it.
- Tests: `tests/unit/test_out_of_scope_rule.py`, `tests/unit/test_eval_scoring.py`.
