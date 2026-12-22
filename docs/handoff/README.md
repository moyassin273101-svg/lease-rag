# Session notes per branch

Rule (Architect, 2026-12-22): `HANDOFF.md` conflicted on almost every pull request, so session
notes go here instead.

- Each pull request adds `docs/handoff/<branch>.md`, the branch name with `/` replaced by `-`.
  A new file per branch never conflicts.
- Content: what a `HANDOFF.md` §5 entry holds. Date, what changed, how it was verified, what is
  open. Facts only; no secrets, contract text or personal data.
- `HANDOFF.md` is not edited by a feature pull request, except a new row in the §6 findings
  table for a NEW finding.
- A small periodic pull request folds these files into `HANDOFF.md` §5, newest first, and deletes
  them. Until then, read the files here together with `HANDOFF.md`.

The rule is also in the git-workflow skill (`.claude/skills/git-workflow/SKILL.md`).
