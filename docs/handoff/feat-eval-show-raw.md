### Eval-only raw answer (LEASE_EVAL_SHOW_RAW) — 2026-12-22
- Branch `feat/eval-show-raw` from `main`. Approved by the Architect.
- `LEASE_EVAL_SHOW_RAW=1` (live agent eval only): for a missed question it prints the model's text
  before grounding (`RAW`) and the numbers of the dropped text (`DROPPED`). Refused unless
  `LEASE_LIVE_AGENT_EVAL=1`, `LEASE_ENVIRONMENT` is development or test, and the database carries
  `lease.test_database=on` at database level (`dbsupport.show_raw_refusal`, unit tests in
  `test_test_db_guard.py`). Test code only: the API and the app never read it or log the text.
- `LEASE_EVAL_TO=n` stops after question n, to rerun one question.
- Errors: a provider 429 stops the eval at once and prints `STOP 429 at question n; resume with
  LEASE_EVAL_FROM=n` (no retry loop); a transient error is retried at most 2 times
  (`dbsupport.eval_after_error`, unit tests). Before, any error was retried up to 4 times, so a
  429 was retried (Q11 rerun of 2026-12-22, about 5-10 requests).
- Q11 run (2 requests, marked test DB): raw «العقد SYN-0002 … ينتهي في 2034‑12‑31، أي بعد سنة
  2030【1】.»; dropped whole because 2030 is in no tool result. Grounding and the prompt unchanged.
