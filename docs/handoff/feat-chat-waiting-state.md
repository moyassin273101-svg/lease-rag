# Session note — feat/chat-waiting-state (2026-12-24)

A clear waiting state in the chat (answers can take over 10 seconds).

- As soon as a question is sent, its answer shows «استُلم سؤالك، بانتظار الإجابة…» until the
  first event (text, result or citations). The message list is a polite live region, so this is
  announced once. The server reports no progress steps, so none are claimed. «جارٍ إنشاء
  الإجابة…» now appears only once something has arrived.
- After 3 seconds: «مضى N ثانية», updated every second. It is visible only (`aria-hidden`), so a
  screen reader is not interrupted every second.
- «إلغاء السؤال» while waiting aborts the request, removes the question and its empty answer,
  puts the question back in the input (unless another was typed) and focuses the input. Once
  text arrives, the existing «إيقاف» (keep partial text, marked incomplete) applies.
- Checks: Vitest 293 passed (3 new, 1 updated); tsc and ESLint clean.
