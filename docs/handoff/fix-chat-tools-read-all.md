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

### Follow-up (Architect decisions) — 2026-12-23
- Why the 40 demo contracts had no dates (F-138): ingestion stores the dates as extracted fields
  (`start_date_gregorian`, `end_date_gregorian`); nothing ever set `contracts.effective_from` /
  `effective_to` (only the fixed dev seed writes them), and the contracts list, the derived
  status and the chat facts read only those columns. Not the Hijri line and not the demo
  confirmation. The rent was already read from the fields.
- Fix (read side, no migration, no grant): `_LIST_CONTRACTS`, `_GET_CONTRACT` and `_FACTS` read
  `COALESCE(row date, extracted Gregorian date of the current document version)`; the derived
  status uses the same end date. Same RLS as before (the fields follow the contract's policy).
  DB test: a contract with no row dates is listed with the extracted dates, is active by the
  extracted end date, and is found by a chat date filter.
- Dev DB counts before the fix (read-only): all 21 text-layer demo contracts have rent, start
  and end fields; of the 19 scanned ones, 8 have all three, 11 miss at least one because OCR
  damaged the line (lost colon, garbled label, garbled digits). The date-line rule now accepts a
  lost colon and a garbled word after the label, and needs a year on the line (unit tests);
  garbled digits or a garbled label stay unread. Existing rows change only when re-extracted.
- `rent_min <= 0` is no filter (`ChatTools._filters`), unit test; `rent_max: 0` stays a filter.
- Dev DB check with this branch's code as the password administrator (reader_all, no city;
  lexical search only, counts only): «من يتحمل الصيانة في عقود الرياض؟» returns 4 passages (2
  from Riyadh contracts); `count_contracts` city «الرياض» 11, all 49, `end_from 2027-01-01` 17.
  `search_passages` has no city filter: the city in a question only ranks the text.
- Dev demo set (decided 2026-12-23): no wipe. After #63 merges, rebuild the API image only.

### Review and decisions, second round — 2026-12-23
- CodeRabbit (4 threads, all fixed and answered): the date fallback reads only the document's
  current extraction run; a date label accepts the colon on the next line again and never takes
  another label's date on the same line; three tests require exactly one results event; the
  test reset restores `effective_from`.
- Known, not changed here: the rent, lessee and unit sub-queries of `_FACTS` (older than this
  branch) do not check the extraction run either; planned with P-21.
- F-139 (High, blocks real data): extracted dates and rent are used unconfirmed. Now: the
  contracts API (`GET /contracts`, `GET /contracts/{id}`) returns `unconfirmed`, the list of the
  dates that are extracted and not verified. The chat `results` rows are NOT marked yet: the
  frontend parser accepts exact row keys only, so a new key would hide the results table; it
  ships with the frontend change in P-21.
- Plan for the admin confirmation of dates and rent: `docs/design/p21-confirm-dates-rent-plan.md`
  (plan only), questions in OPEN-26 (the number 25 is taken by #61).
- Next, separate small PR after #63: optional city filter for `search_passages`.
- OPEN-26 decided by the project lead (2026-12-23) and recorded; the P-21 plan is updated with
  the five decisions (new permission `contract:confirm_terms`, "not stated" marks, one-by-one
  reconfirmation, review flag after a differing reprocessing, Hijri dates).
- Merged `origin/main` (after #59): one conflict in the eval file, both fields kept (`names`
  from #59, `answer` from this branch).
