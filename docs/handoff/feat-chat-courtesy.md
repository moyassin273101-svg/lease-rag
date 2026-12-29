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
