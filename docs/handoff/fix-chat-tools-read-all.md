### Chat tools and contract:read_all; payments due — 2026-12-23
- Branch `fix/chat-tools-read-all` from `main`. Reported by the project lead: the administrator
  (reader_all, no city grants) sees contracts on the contracts page, but the chat tools return
  nothing.
- Finding: not reproduced. Every chat tool reads through the caller's transaction under RLS; the
  `app.contracts` policy already includes `contract:read_all`, and the city filter matches over
  the whole catalogue for read_all (`ChatTools._filters`). New DB tests
  (`test_chat_tools_read_all.py`) pass on the synthetic seed for every tool: admin and reader
  (read_all, no city) get every non-archived contract in list, count and aggregate; search finds
  a DAMMAM passage; get_contract reads a contract outside city_a's cities; city_a still sees only
  its cities; nocity sees nothing; the `filters` of the results event name a matched city for
  read_all and never another city for a city reader. No code change and no grant was needed.
- Dev DB (read-only counts, no names): the administrator holds administrator + reader_all and no
  city; 49 non-archived contracts; 40 of them (the demo corpus) have no start or end date on the
  contract row, so any date-filtered tool question finds nothing for them, for every user.
  Archived contracts are shown to the administrator on the contracts page but never read by the
  chat tools (by design).
- Payments due: no payment schedule is extracted. Tools prompt rule 9: a question about payments
  or instalments due in a period calls no tool and answers one fixed sentence
  (`NO_PAYMENT_SCHEDULE`, no number), which grounding lets through like `NO_INFORMATION`; any
  other uncited text is still replaced. «لا تذكر» is now rule 10. Unit tests. Eval question 31
  (added last, so 1-30 keep their numbers).
- «من ·» chip: the UI renders a server value; `formatRiyal(0)` is «٠ ريال», and «٠» looks like a
  dot, so the chip was most likely «الإيجار من ٠ ريال» from `rent_min: 0` sent by the model and
  echoed by the server (accepted: `ge=0`). Not changed; see the report.
- Local test runs: `.env.dev` now enables the password login, which turns the development login
  off; the DB tests log in with the development login, so they need
  `LEASE_PASSWORD_LOGIN=false LEASE_DEV_AUTH=true` for local runs (CI sets its own environment).
