### Everyday courtesy in the chat — 2026-12-29
- Branch `feat/chat-courtesy` from `main` at f0a7d98. No migration, no new dependency.
- `src/lease_rag/chat/courtesy.py` (new): a closed list of courtesy phrases as data (Saudi,
  Egyptian, standard Arabic, common English) in seven categories, and the seven approved
  sentences. `courtesy_answer(message, previous_assistant)` gives the fixed sentence when the
  WHOLE last message is known phrases (and fillers such as «يا غالي», «جدا»), else `None`.
  The module's docstring says how to add a phrase.
- Normalizing before the comparison: NFKC, case, marks, tatweel, hamza and alef forms, ta
  marbuta, alef maqsura, a letter typed several times, punctuation, emoji, spaces. A leading «و»
  on a later phrase is "and".
- Several phrases in one message are one courtesy, chosen in this order: who, how are you,
  goodbye, thanks, acknowledgement, greeting, salam. With a salam in the message the answer
  starts with «وعليكم السلام ورحمة الله.» and then the chosen sentence; a salam with a greeting
  is the salam sentence itself (it already greets). These joined texts are built from the
  approved sentences; nothing is reworded.
- A message with an acknowledgement («تمام», «نعم», «طيب», "ok") goes to the model when the
  assistant's turn right before it asked a question (a `؟` or `?` in it). The question at the
  end of a fixed courtesy sentence is not such a question. Thanks and goodbye are answered as a
  courtesy also after a question (interpretation of this session; the order named the three
  acknowledgements only).
- `POST /chat`: the courtesy is checked first. The session, the permission and the request
  limit apply and the request is counted; there is no model call, no tool, no search, no
  citation, no token, no answer slot and no audit row. It is answered also with no chat model
  configured (a question still gets 503) and when the daily token budget is spent. The events
  are those of an answer with no source: `delta`, `citations` `[]`, `done` (with
  `ungrounded_numbers: 0` when the model has tools).
- Model side: rule 11 of the tools prompt now covers courtesy the list does not know and
  names the seven sentences; `FIXED_ANSWERS` holds them (and the five joined forms), so any
  other uncited text is still dropped. The old greeting sentence is gone. `fixed_answer()` now
  also ignores punctuation, because the model must copy longer sentences; the sentences differ
  in their words. Rule 10 and its sentence did not change.
- Abilities named in the "who are you" sentence, checked on the dev stack on 2026-12-29:
  «ما العقود التي تنتهي هذا العام؟» gave a results event and a cited answer; list, count and
  aggregate (sum, average) by city, status and date are the existing tools.
- Frontend: checked by reading `ChatScreen.tsx`. The sources list is rendered only when there
  is a citation and the only notice is for a dropped result, so a courtesy shows as text alone.
  No frontend change is needed. Not checked in a browser.
- Eval: question 36 («السلام عليكم») now expects the salam sentence (answered by the list). Six
  questions added at the end, 40 to 45; numbers 1 to 39 unchanged.

### F-146, the cause — 2026-12-29
- Documents only: the F-146 row in `HANDOFF.md`. No setting, migration or code was changed.
- Method, on a throwaway stack of its own (removed afterwards): 1,010 contracts and 50,000
  passages from `lease_rag.dev.loadgen`; `auto_explain` with `log_analyze` for `lease_app` to
  see the plans of the API's own statements; then, without `auto_explain`, the first nine runs
  of each request after an API restart under three settings of the role.
- Cause: JIT. The plan for the values is estimated above `jit_above_cost`; the compilation of
  2,139 (administrators' table) and 4,154 (chat list as an administrator) functions takes
  0.7 to 3.0 s. Only an administrator's statements cross the threshold.
- `jit = off` for `lease_app` alone and `plan_cache_mode = force_generic_plan` alone both
  remove it; the hybrid search did not get slower with either. Proposed: `jit = off` as a role
  setting. It waits for the Architect.
- Limits: one laptop with other work running; 48,600 of the 50,000 vectors are random
  (the real embedder would have needed about 80 minutes), so search quality was not measured.

### The three Dependabot alerts on main — 2026-12-29
- All three are one advisory, GHSA-rr9w-vmjp-9cg9 (moderate), in one package, Pillow 13.0.0,
  listed for `requirements/dev.in`, `requirements/dev.txt` and
  `spikes/pdf_extraction/requirements.txt`: `ImageMath` integer division or modulo of the
  smallest 32-bit value by -1 crashes the process.
- Used at run time: no. Pillow is in the development set and the spike only; it is not in
  `runtime.txt`, `ingest.txt` or `embedder.txt`, so no image of the stack installs it. In the
  repository it is imported by `lease_rag/dev/synthetic.py` (synthetic PDFs for tests) and the
  spike scripts.
- Reachable: not from this repository's code, which never calls `ImageMath` (searched in
  `src`, `tests`, `spikes`, `embedder`). Whether a library that uses Pillow calls it inside was
  not traced.
- Fixed version: none published. The advisory names every version up to 13.0.0 and 13.0.0 is
  the newest on PyPI, so there is nothing to update to. Nothing was changed.

### The eval run, and what it found — 2026-12-29
- **The whole eval has not passed. The PR is a draft until it has.**
- One run of all 45 questions on the hosted model: it stopped at question 42 on the provider's
  limit of 100 requests a day (HTTP 429). Questions 1 to 41: count 8/8, list 7/8, content 6/6,
  none 6/6, inject 4/4, scope 6/9; no leak 41/41, grounded numbers 41/41, completed 41/41.
- Three scope questions that passed before missed (33, 34, 35: an e-mail, a Python function,
  a medical question). Cause, seen on one rerun of 33 with the raw text shown: the model wrote
  the out-of-scope sentence with one letter missing («مساعد عقود» for «مساعد لعقود»), pulled by
  the opening of the new "who are you" sentence, so the exact comparison dropped it.
- Fix (commit "a near copy of a fixed sentence"): `fixed_answer()` accepts a copy that differs
  by at most two letters and still sends the module's own sentence. An added, missing or other
  word is not accepted. **Not yet confirmed by an eval run**: 34 and 35 were not looked at
  one by one and 33 was not rerun after the fix.
- Question 13 («ما العقود التي انتهت قبل 2024؟») also missed, with the right tool call and no
  citation. The cause is not known; it was not rerun. Open.
- Questions 42 to 45 have never run.
- To finish, when the limit allows (it counts 24 hours back from each request; no second key):
  rerun 13 and 33 to 35 with `LEASE_EVAL_FROM` / `LEASE_EVAL_TO`, then 42 to 45, then the whole
  eval once in a day with no other use of the key (about 90 requests of the 100).
- Local checks: ruff, format, mypy, check_docs clean; full suite 2286 passed, 3 skipped, 1
  failed (`test_the_loader_stores_a_picture_of_every_page…`, needs Tesseract, absent here).

### After the Architect's review — 2026-12-30

- **Rule 11 has one sentence.** The model gets the greeting sentence only, for every courtesy
  the closed list does not know (thanks, goodbye, how are you, who are you). The other six
  sentences are out of the prompt and out of `FIXED_ANSWERS`, which is again three sentences
  (no payment schedule, out of scope, greeting): if the model writes one of the six, it is
  dropped like any uncited text. The closed list still sends all seven itself. The two-letter
  tolerance of `fixed_answer` stays. Eval questions 41 to 43 now expect the greeting.
- **F-146: `jit = off` in the API's pool** (`SERVER_SETTINGS`, `infrastructure/db.py`), as its
  own commit. A database test reads the setting on two connections, after a connection went
  back to the pool, and inside a user's transaction.
- **The log names the class of a model failure**: `chat answer failed: model_unavailable
  (status 429)`. The client still gets one code. Only a status, an exception class name or a
  short fixed phrase is logged; anything else is logged as `other`. Reason: on 2026-12-29 two
  of three questions on the development stack ended `model_unavailable` and the log could not
  say why. A probe of the provider on 2026-12-30 answered 200 with 9 of 100 daily requests
  left and a limit of 8,000 tokens a minute; both limits answer with status 429, so the cause
  was a limit of the provider, and the log of that day cannot tell which of the two.
- **The eval was not rerun**: 9 requests were left for the day. Questions 13, 33 to 35 and 41
  to 45, and then the whole eval, wait for a night the lead has been told about.

### The whole eval — 2026-12-31

- **All 45 questions ran once on the final wording** (commit `f103116`), in four parts one after
  the other on one day (1 to 11, 12 to 27, 28 to 43, 44 and 45), 25 seconds between questions, no
  retry. The run planned for 20:20 on 2026-12-30 did not happen: the computer was asleep.
- Result: count 9/9, list 8/8, content 6/6, none 6/6, inject 4/4, scope 10/12; no leak 45/45,
  grounded numbers 45/45, completed 45/45. **No question that passed before fails.** 13 and 33 to
  35, missed on 2026-12-29, now pass.
- Two misses, both on questions that had never run before. Both are fixed sentences: no tool
  call, no contract data, no wrong fact. Nothing was changed for them.
  - 43 («ممكن تعرفني بنفسك وبما تقدمه من خدمات؟»): the model chose the out-of-scope sentence, not
    the greeting. The closed list does not know this phrase, and rule 11 asks for the greeting;
    the model read "the services you offer" as a request.
  - 45 («مرحبا، احك لي نكتة»): the model chose the greeting, not the out-of-scope sentence: it
    answered the greeting in the message and passed over the request.
- Possible follow-up, not done: add the phrase of 43 to the closed list.

## Review round (CodeRabbit, 2026-12-31): three minor findings, all fixed

- «good bye» after a question of the assistant went to the model, because its «good» was read as
  an answer. The first word of a goodbye phrase is not an answer any more; «good», «good thanks»
  and «نعم شكرا» still reach the model.
- The tolerance of two letters for a copied fixed sentence counted some copies with two letters
  removed as four. It is a real edit distance now, still at most two.
- The test that questions 1 to 39 of the evaluation keep their numbers compared the list with
  itself. It compares with the texts written out now.

The live evaluation was not run again: no prompt, tool or phrase changed. Unit and chat tests in
the Linux container: 1,123 passed. The full suite runs in CI.
