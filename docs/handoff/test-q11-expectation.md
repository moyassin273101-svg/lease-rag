### Q11 eval expectation — 2026-12-23
- Branch `test/q11-expectation` from `main`. Architect decision.
- Q11 «أي العقود تنتهي بعد سنة 2030؟» rerun on main (2026-12-23, LEASE_EVAL_SHOW_RAW): right tool
  (`end_from` 2031-01-01), answer names SYN-0002 with a citation, grounded; the intro line repeating
  2030 was dropped. Scored incorrect only because the text did not state 2031-01-01.
- Decision: that answer is correct; the applied range is shown by the filter chips (#53). Q11 is
  now correct when every expected contract number appears in the answer and is cited, and no
  other contract is cited. The "must contain 2031-01-01" requirement (`Q.states`) is removed.
- Rule 7 and grounding unchanged.
- Eval status: questions 1-15 done (clean run on main); resume with `LEASE_EVAL_FROM=16`.
