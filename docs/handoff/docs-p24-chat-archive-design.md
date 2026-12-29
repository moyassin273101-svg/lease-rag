### P-24 chat archive, contract and migration design — 2026-12-29
- Branch `docs/p24-chat-archive-design` from `main` at f0a7d98. One document, no code, no
  migration, no PR: it stops for the Architect's review.
- `docs/design/p24-chat-archive-design.md`: what is stored, migration 0038 (three tables, the
  indexes, RLS and grants, the two functions replaced), the additions to `POST /api/chat`, the
  four new routes, the access re-check, threats, tests.
- Section 8 lists four differences from `p22-p24-plan.md` and eight questions. Nothing is to
  be built before they are answered.

### After the Architect's review — 2026-12-30

Approved to build with five corrections, now written into the design: (a) every tool answer
stores its access scope (the caller's cities, or "all") and is shown only while the caller
holds all of it; (b) a missing `save` means not saved, the frontend sends `"save": true`;
(c) a courtesy with no conversation yet starts none; (d) parallel turns take adjacent
positions in completion order, a deleted conversation is never created again, a limit reached
in parallel gives `saved: false`; (e) the definer functions get `SELECT` on their filter
columns only. The eight questions are answered in section 8. The exact contract for the
frontend is section 9. The build goes on its own branch; its PR is opened as a draft after
#92 is merged.
