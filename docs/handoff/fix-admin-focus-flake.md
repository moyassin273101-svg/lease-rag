### Admin focus flake: focus moved in the commit, not after it (frontend) — 2026-12-24
- Branch `fix/admin-focus-flake` from `main`. Changed `frontend/src/screens/admin/common.tsx` and
  `frontend/src/screens/Admin.test.tsx`.
- Cause: a real gap in the component, not only an early assertion. `DoneNotice`, `useFocusReturn`
  and `ConfirmStep` moved focus in passive effects (`useEffect`). After a change, the reload
  removes the button that had focus in one commit, and the passive effect that moves focus to the
  message runs in a later scheduler task, so focus rests on `<body>` in between. Testing Library's
  `findBy…` drains one `setTimeout(0)` after the DOM matches; when the scheduler task came later
  (a busy CI runner), the assertion saw `<body>`.
- Fix: the three focus moves are layout effects, so focus moves in the same commit. No retry,
  skip or longer timeout.
- Proof: the deactivation test records `document.activeElement` from a `MutationObserver` at the
  moment the message enters the DOM (before any passive effect). With the old passive effect it
  fails every time (`<body>`); with the fix it passes. Vitest 255 passed; four parallel runs of
  `Admin.test.tsx` passed; tsc and ESLint clean.
- The #60 flake («cancelling an edit form returns focus…») uses `useFocusReturn` too, now a layout
  effect. That test clicks through `fireEvent` (inside `act`, which flushes passive effects), so
  the same gap could not be shown there deterministically; it was not reproduced locally.
- Open: nothing.
