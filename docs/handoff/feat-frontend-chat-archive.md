### Chat archive in the frontend (P-24) — 2026-12-30
- Branch `feat/frontend-chat-archive` from `main` (3a4e8b0, with #93). Built against section 9 of
  `docs/design/p24-chat-archive-design.md` on `origin/feat/chat-archive`, which is not merged into
  this branch. Changed only `frontend/` and this note. No new dependency.
- The backend (#96) is merged and `main` with it is merged into this branch (2026-12-31).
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
- Real end-to-end test (2026-12-31), new `e2e/chat-archive.spec.ts`: scenario 32 (save, reopen
  after a reload, continue, delete, `404` for user B) and 33 (an answer hidden after user A loses
  the city of its contract, back with the city). `agentic-ui.spec.ts` reads a saved table back after
  a reload. No difference between the API and the stub was found in what these scenarios cover.
  Only in the stubbed tests: `409 conversation_limit` and `conversation_full`, `saved: false`,
  «عرض المزيد» and deleting all.
- Whole CI sequence run locally on a disposable stack (`lease-rag-e2e`): see the PR.
- Review round of #94 (CodeRabbit, 2026-12-31): four minor findings, all fixed. An answer saved late
  no longer ties the page to a conversation it left; «عرض المزيد» waits while the list is read again
  (each with a test that failed on the old code). The request guard also covers the extra browser
  contexts of `chat-archive.spec.ts`, not yet those of the older specs; the stubbed back-button
  check tells the two conversations apart. Vitest 567 passed.
