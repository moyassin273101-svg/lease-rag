### Chat: Enter sends the question — 2026-12-29
- Branch `feat/chat-enter-sends` from `main` (92eb306, with #89). Asked for by the lead after
  using the chat. Changed only `frontend/` and this note. No new dependency, no API change.
- In the question field Enter calls the form's own `requestSubmit()`, so the key and the button
  share `send` and its checks (trimmed text, the two-in-flight limit, the port). Shift + Enter is
  left to the browser (a new line).
- Enter does not send: during an input-method composition (`isComposing`, or `keyCode` 229),
  with Ctrl, Alt or Meta (all three left to the browser), when the key repeats, when the text is
  empty or only spaces, or while an answer is on its way (the text stays). In the last three
  cases the key makes no new line either: a plain Enter never does, that is Shift + Enter.
- "An answer on its way" is ANY answer still streaming. The button still allows a second
  question while one is streaming (`CHAT_MAX_IN_FLIGHT` = 2, unchanged); Enter does not.
- Touch (`pointer: coarse`, `utils/pointer.ts`, follows changes): Enter makes a new line, the
  button sends, and the hint leaves the Enter sentence out. Unit tests' DOM has no `matchMedia`:
  then the pointer counts as fine.
- Hint: «Enter للإرسال، وShift + Enter لسطر جديد.» before the existing sentence, in the same
  paragraph the field's `aria-describedby` names. The send button is unchanged.
- After a send the focus is put back in the field, also when the button was pressed; not when
  that send fills the limit, because the field is disabled then.
- Looked at, nothing changed: a fixed answer without citations (greeting, out of scope) is the
  sentence alone. The sources list is drawn only for a non-empty citation list and the alert
  only for a problem; a test now holds this for both sentences of `grounding.py`.
- Checks: Vitest 517 passed (17 new in `Chat.test.tsx`); tsc (app and e2e), ESLint clean.
  Playwright on my own stack `lease-rag-e2e` (fake chat model): scenarios 30 and 31 pass, whole
  suite 46 passed, 12 skipped (uploads, agentic, password: not enabled in this run), 0 failed.
  Port 5173 was held by a dev server that is not mine, so mine ran on 5183 with a local-only
  override for the API's trusted origin; nothing of that is committed. Stack removed afterwards.
- CodeQL on the first push: two alerts (a hand-escaped pattern in two tests); the tests now
  compare the hint as an exact string. CI green on the second commit.
- CodeRabbit (one review, on the second request: the first was refused by its review limit),
  three Minor threads, all valid, fixed in one push:
  - the touch scenario made its own browser context, outside the guard against requests
    leaving localhost; it now uses the fixture's context with `test.use`;
  - a send that fills the two-answer limit disables the field: the focus is now given back
    when the field is usable again, unless the user moved it elsewhere meanwhile;
  - while an answer is on its way the hint said Enter sends although it does not; it now says
    «Enter لا يرسل قبل اكتمال الإجابة؛ زر «إرسال» يرسل، وShift + Enter لسطر جديد.» for that
    time. The wording is mine, not the lead's: to be confirmed.
  Vitest 519 passed (two new tests seen to fail without their fixes); whole Playwright suite
  again 46 passed, 12 skipped, 0 failed.
