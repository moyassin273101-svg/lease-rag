### Chat archive in the frontend (P-24) — 2026-12-30
- Branch `feat/frontend-chat-archive` from `main` (3a4e8b0, with #93). Built against section 9 of
  `docs/design/p24-chat-archive-design.md` on `origin/feat/chat-archive`, which is not merged into
  this branch. Changed only `frontend/` and this note. No new dependency.
- **Merge after the backend.** The page sends `"save": true` by default; the API of today's `main`
  refuses the unknown key with `422`, and has no `/api/chat/conversations`.
- `screens/ChatPage.tsx` (new) holds the list and the open conversation; `screens/ChatScreen.tsx`
  stays the conversation itself. Route `/chat/:conversationId?`: the ID is the only part of a
  conversation in the address, so reload and the back button read it again from the server.
- Saving: on by default, one new question with `conversation_id`. «لا تحفظ هذه المحادثة» sends
  exactly the request of before (no `save` key, history included). It can be chosen while nothing
  was answered or stored: before the first question, and after a greeting that starts no
  conversation, a stopped or failed first answer, or `409 conversation_limit`.
- Before the first answer has brought the ID, neither Enter nor the button sends; the field stays
  usable. In a conversation that has its ID, two answers in flight are allowed as before.
- `saved: false` and a `404` on a question: the ID is dropped, the screen stays, and the page says
  that the next question starts another saved conversation in which the assistant does not see what
  came before. `409 conversation_full`: the question is kept and goes along to a new conversation.
- Opening or starting another conversation stops an answer on its way, as leaving the screen does.
- Reopened: stored `results` have no position in the text, so they are shown before it. The panel
  of a citation says that the passage is not saved with the conversation. The date of an answer is
  the day in the reader's own time zone.
- Fixed on the way: the citation chip had no space between number and page, which axe reports as
  `label-content-name-mismatch`; no earlier scan had a chip on the screen.
- Wording that is mine, to be confirmed: every sentence that neither the order nor the contract
  gives (the constants at the top of `ChatScreen.tsx`, `ChatPage.tsx`, `ConversationList.tsx`).
- Checks: Vitest 565 passed; tsc (app and e2e) and ESLint clean; stubbed Playwright 13 passed,
  3 of them new (`e2e/chat-archive-stubbed.spec.ts`: axe, keyboard, narrow screen). Scenarios 30
  and 31 (`chat-enter.spec.ts`) passed with the sign-in stubbed, not against the real API.
- Open: the end-to-end test against the real API, after the backend's PR is merged and the lead
  says so. Until then the chat scenarios of the `e2e` job (not required) fail on this branch.
