### No question numbers in answers (rule 7) — 2026-12-22
- Branch `fix/no-question-numbers` from `main`. Approved by the Architect.
- Q11 raw answer (LEASE_EVAL_SHOW_RAW, #54): «... ينتهي في 2034-12-31، أي بعد سنة 2030【1】.»; the
  sentence was dropped whole because 2030 is in no tool result.
- `TOOLS_SYSTEM_PROMPT` rule 7: state the applied range exactly as echoed (تنتهي من 2031-01-01);
  never repeat a number from the question that no tool returned. Grounding unchanged. Unit tests
  for the rule and for the unchanged drop.
- Q11 rerun on this branch: not done; Groq answered 429 (daily quota). Rerun Q11 alone
  (`LEASE_EVAL_FROM=11 LEASE_EVAL_TO=11`, needs #54) after the quota resets.
