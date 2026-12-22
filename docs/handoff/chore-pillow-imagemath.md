### Pillow advisory (F-137) and a Semgrep guard — 2026-12-22
- Branch `chore/pillow-imagemath` from `main`.
- Dependabot #1-#3 (moderate): GHSA-rr9w-vmjp-9cg9, Pillow <= 13.0.0, `ImageMath` integer division
  and modulo can crash the process. No patched version exists (13.0.0 is the latest on PyPI).
- Triage: `ImageMath` is used nowhere; Pillow is dev/test only (via `reportlab`,
  `requirements/dev.txt`) and in the PDF spike, not in the runtime or ingest images.
- Decision (project lead): alerts left open, not dismissed. HANDOFF §6 row F-137 (Info): bump via
  the hashed locks when a fix ships.
- Semgrep rule `lease-rag-no-pil-imagemath` in `.semgrep/lease-rag.yml` flags any import or call of
  `PIL.ImageMath` (resolved through the import, so a local name `ImageMath` is not flagged); cases
  in `.semgrep/tests/lease-rag.py`.
- Verification: `semgrep --test` 9/9 (Semgrep 1.188.0, local image, no network); project scan of
  the repository finds nothing; `check_docs.py` OK.
