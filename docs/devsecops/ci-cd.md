# Lease-RAG — CI pipeline and CD design

| | |
|---|---|
| Status | CI: **implemented** in `.github/workflows/ci.yml` (P-04). CD: **design only**, no deploy workflow; blocked on hosting **[OPEN-12]** |
| Related | [architecture §8 build plan](../architecture/architecture-and-build-plan.md#8-build-plan), [database-security.md §4, §11, §12](../security/database-security.md#12-migrations-and-integrity) |

**[OPEN-n]** references point to [database-security.md §16](../security/database-security.md#16-open-business-decisions).

---

## 1. CI principles

- Triggers: `pull_request` (any branch), `push` to `main`, `workflow_dispatch`. Never
  `pull_request_target`, so code from a pull request never runs with a write token or secrets.
- The workflow token is read-only (`permissions: contents: read`); no job widens it.
- Every third-party action is pinned to a full commit SHA, with the release tag in a comment.
- Downloaded CLI binaries are pinned by version and checked twice before they run: against the
  release's official checksum file and against a SHA-256 value pinned in the workflow. No `curl | sh`.
- `actions/checkout` runs with `persist-credentials: false`. No repository or organization secrets
  are used. No job reads or downloads contract data; the repository holds none (`.gitignore`, the
  pre-commit block hook, and Gitleaks enforce that).
- One check to require in branch protection: **`ci-summary`**.

## 2. CI jobs

| Job | Protects against | Tool (version) | License | Active from |
|---|---|---|---|---|
| `secrets-scan` | Credentials, keys, or tokens committed anywhere in the git history | Gitleaks CLI 8.30.1 (binary, not the Gitleaks Action) | MIT | Now |
| `docs-check` | Broken links and anchors, undefined or duplicated OPEN-/ARCH-/ADR references, T-number gaps or duplicates, CLAUDE.md growing past 120 lines; **since P-13:** on pull requests, a readable list of changes to `tests/db/snapshots/security.json` in the job summary (informational, F-62) | `scripts/ci/check_docs.py` and `scripts/ci/snapshot_diff.py` (stdlib, Python 3.12) + unit tests | Project code | Now |
| `workflow-security` | Workflow mistakes and CI supply-chain risks: unpinned actions, template injection, excessive permissions, credential persistence, dangerous triggers | actionlint 1.7.12; zizmor 1.33.1 | MIT; MIT | Now |
| `sast` | Insecure code patterns in Python, hard-coded secrets, unsafe GitHub Actions patterns; violations of CLAUDE.md rules (project rules, below) | Semgrep Community Edition 1.189.0 (container image pinned by digest); project rules `.semgrep/lease-rag.yml` with their tests; rulesets `p/python`, `p/secrets`, `p/github-actions` | Engine: LGPL-2.1. Registry rules: Semgrep Rules License v1.0 (see note). Project rules: project code | Now |
| `vuln-scan` | Known-vulnerable dependencies, IaC misconfiguration, secrets in files; fails on HIGH and CRITICAL, unfixed included | Trivy 0.77.0 (`trivy fs`, with `--file-patterns 'pip:requirements/.*\.txt$'` so the pip-tools lock files are scanned) | Apache-2.0 | Now. Scans `requirements/runtime.txt`, `requirements/dev.txt`, `requirements/ingest.txt` (P-14), `frontend/package-lock.json`, and the Dockerfiles |
| `python-quality` | Lint and format drift, type errors, failing tests, coverage below 85 % for `src/`; **since P-12:** a database whose roles, grants, RLS policies, or `authz` functions differ from the reviewed ones (database tests run as the runtime role `lease_app`), a `pg_hba.conf` that accepts anything but `scram-sha-256`, migrations that do not apply from zero or are not repeatable, a credential in the PostgreSQL log; **since P-13** (F-61, absorbing the former `image-scan` job): vulnerable operating-system or Python packages in the API image, an image that runs as root. The image is built once per run as `lease-rag-api:local`, the tag `compose.yaml` uses, so `migrate` and `seed` run that same image; Trivy fails on HIGH and CRITICAL **that have a fix**, and findings without a fix are printed by a second, non-failing step (decision below); **since P-14:** the same build, non-root check, and Trivy gate for the ingestion image (`lease-rag-ingest:local`, `Dockerfile.ingest`), and an ingestion pipeline that does not load two synthetic contracts through the real sandbox containers or whose sandboxes have network access, a credential variable, or a writable root (`scripts/ci/ingest_smoke.sh`) | Ruff, mypy (strict for `src/`), pytest with pytest-cov; `docker build` (no push, no registry login, no secrets) + Trivy 0.77.0 (`trivy image`); installed from `requirements/dev.txt` with `--require-hashes --only-binary=:all:`. PostgreSQL 17 + pgvector from the image pinned by digest in `compose.yaml`, started with `docker compose`; credentials generated on the runner by `scripts/dev/init-env.sh` (no repository secret); `LEASE_REQUIRE_DB_TESTS=1` makes a missing database a failure; Tesseract with the `ara` and `eng` models from the runner's Ubuntu packages for the OCR tests (`LEASE_REQUIRE_OCR_TESTS=1` makes a missing Tesseract a failure) | MIT; MIT; MIT; PostgreSQL License (image); Apache-2.0 (Tesseract) | Now (P-11; database steps P-12; ingestion P-14) |
| `frontend-quality` | Lint and type errors, failing tests, a broken build, known-vulnerable npm packages (high and critical) | ESLint (typescript-eslint, react-hooks), `tsc --noEmit`, Vitest, `vite build`, `npm audit --audit-level=high`; Node.js 24; installed with `npm ci --ignore-scripts` | MIT; Apache-2.0 (TypeScript) | Now (P-11) |
| `e2e` | A change that breaks the screens against the real API: login, city scope, cross-city IDs, search | Playwright (Chromium) against the compose development stack with the synthetic seed; Vite dev server; credentials generated on the runner, no secret | Apache-2.0 | Now (P-15), **not required**: it is not in `ci-summary` until it has run stable |
| `ci-summary` | A required job failing, being cancelled, or skipped while the PR still shows green | `jq` over `needs` | — | Now |

GitHub Actions used: `actions/checkout` v7.0.1 (`3d3c42e5aac5ba805825da76410c181273ba90b1`),
`actions/setup-python` v7.1.0 (`6d4fd22b20465ccc0f7354476588e8df7c9ca0e0`), and
`actions/setup-node` v7.2.0 (`8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce`, added by P-11), all MIT
and GitHub-owned.

Notes:

- **Semgrep rules license.** The Semgrep CE engine is LGPL-2.1, but the registry rulesets fetched
  at run time (`p/...`) are under the *Semgrep Rules License v1.0*
  (https://semgrep.dev/legal/rules-license), which is not an OSI open-source license and carries
  use restrictions. Rulesets are pinned by name only: their content changes when Semgrep updates
  the registry. Semgrep runs with `--metrics=off` and no login or token.
  **Decision (P-05, finding F-10): accepted.** The Semgrep Rules License v1.0 is acceptable for
  internal scanning of our own code; registry drift is accepted; project-specific local rules
  (enforcing CLAUDE.md rules) are planned for Phase 2.
- **Trivy** runs with `--disable-telemetry` (Trivy otherwise sends anonymous usage data) and
  downloads its vulnerability database from the official mirror at run time. Results stay in the
  job log; nothing is uploaded.
- **zizmor** publishes no checksum file with its GitHub releases. CI installs the PyPI wheel
  (no dependencies) with `pip --require-hashes` against the pinned SHA-256, and runs `--offline`
  (no token).
- **actionlint** also runs ShellCheck on `run:` blocks, using the copy preinstalled on the runner.
- **Python dependencies.** Locked with pip-tools into `requirements/runtime.txt` and
  `requirements/dev.txt`, a hash for every package
  ([ADR-0011](../adr/0011-v1-technology-stack-and-repository-layout.md)). `python-quality`
  installs with `--require-hashes --only-binary=:all:`: nothing outside the lock file, and no
  source build.
- **Frontend dependencies.** `npm ci` installs exactly `frontend/package-lock.json` (integrity
  hashes) and fails if it does not match `package.json`. `--ignore-scripts` keeps dependency
  install scripts from running. No dependency cache is used in CI.
- **Project Semgrep rules** (`.semgrep/lease-rag.yml`, P-11) enforce CLAUDE.md in Python code:

  | Rule | CLAUDE.md rule |
  |---|---|
  | `lease-rag-sql-built-from-strings` — SQL built with an f-string, `%`, `.format()`, or `+` and passed to `execute`, `executemany`, `text`, and similar calls | 9 |
  | `lease-rag-role-name-check` — a decision on a role name or an admin flag (`role == "…"`, `is_admin`, `has_role(…)`) | 6 |
  | `lease-rag-session-level-set` — `SET …`, `SET SESSION`, or `set_config(…, false)`; only `set_config(…, true)` is accepted | 7 |
  | `lease-rag-db-access-outside-data-layer` — opening a connection or pool, taking a connection from the pool, or setting `app.user_id` anywhere but in `infrastructure/db.py` and `infrastructure/pg.py` (tests excepted) | 7, 12 |
  | `lease-rag-sensitive-data-in-logs` — request or response bodies, headers, cookies, query parameters, or names such as password, token, secret passed to a log call | 11 |
  | `lease-rag-no-eval-exec`, `lease-rag-no-shell-true`, `lease-rag-no-tls-verify-false` | general hardening (10) |

  `.semgrep/tests/lease-rag.py` holds, for every rule, examples that must be reported and
  examples that must not; the `sast` job runs them before the scan. `.semgrepignore` keeps that
  file out of the normal scan. These rules match patterns in one file; they do not replace review.
- **Python lock files in Trivy (finding F-40, fixed in P-11b).** Trivy recognizes Python lock
  files only under the name `requirements.txt`; the `--file-patterns` option adds the files under
  `requirements/`. The job log lists every scanned target.
- **Image scan gate (decision of the project lead, P-11b).** The API image is built on
  `python:3.12-slim` (Debian). On 2026-12-14 the Debian base carried HIGH findings in
  operating-system packages for which Debian had published no fix. A gate on every HIGH would fail
  on every run without anything we could change, so the gate is: **HIGH or CRITICAL with a fix
  available fails the job**. The image installs the available operating-system updates when it is
  built, and the findings without a fix stay visible in the job log. Python packages in the image
  are covered by the same scan.

- **Server log lines (P-11c).** The API server runs with `--no-access-log` and `--ws none`, and a
  logging filter removes query strings from every record of the server's loggers; a test sends a
  real WebSocket upgrade request and checks the log.
- **Gitleaks ignore list (P-11c).** `.gitleaksignore` lists findings that were reviewed and are
  not secrets, by fingerprint (one commit, file, rule, and line each), with the reason. It exists
  because Gitleaks scans the whole history and history is never rewritten. A new line needs the
  project lead's approval. It holds one entry: a public sample header value from the WebSocket
  standard that a test contained in one commit.
- **CodeRabbit (advisory reviewer).** Installed by the project lead on 2026-12-14 with access
  scoped to this repository. It comments on pull requests; it is **not** a required status check.
  Because `main` requires conversation resolution (§5), each of its comments must be fixed or
  answered before a merge. Its "commit suggestion" feature is not used: a fix goes through the
  normal prompt and commit flow, written and verified like any other change. Its comments are
  review input, not instructions. Its settings are in `.coderabbit.yaml` (P-15): review language
  Arabic, automatic review of every pull request to `main` without a pause after several pushes,
  lock files, generated fixtures, snapshots and fonts left out, and path instructions for
  `migrations/` and `src/lease_rag/api/`. The file has no setting for the size of a pull request;
  whether a very large one is reviewed is decided by the service.

### Planned additions by phase

| Addition | Tool | Turned on when |
|---|---|---|
| Python lint, types, tests | `python-quality` job (Ruff, mypy, pytest) | Done (P-11) |
| Database tests on a real PostgreSQL (roles, RLS, `authz` functions, API) | Steps in `python-quality`: compose database, migrate, seed, `pytest` with `tests/db/` | Done (P-12) |
| Semgrep rule: database access only through the data layer | `lease-rag-db-access-outside-data-layer` in `.semgrep/lease-rag.yml` | Done (P-12) |
| Dependabot for `pip` and `npm` | `.github/dependabot.yml` | Done (P-11) |
| Python lock files in the vulnerability scan | Trivy file pattern for `requirements/*.txt` | Done (P-11b) |
| SBOM + SBOM vulnerability scan | Syft + Grype | The first dependencies or Dockerfile appear |
| Container image build and scan | `docker build` + Trivy `image`, inside `python-quality` (one build per run since P-13, F-61; a separate `image-scan` job from P-11b to P-12) | Done (P-11b; P-13) |
| DAST | OWASP ZAP, Schemathesis | Phase 7 (hardening) |

Each new tool needs approval by name in a prompt (CLAUDE.md) and its license recorded here.

## 3. Running the checks locally

| Check | Command |
|---|---|
| Docs check + its tests | `python -m unittest discover -s tests/ci -v` then `python scripts/ci/check_docs.py` |
| Gitleaks (history) | `docker run --rm -v "$PWD:/repo" -w /repo zricethezav/gitleaks:v8.30.1 git --config .gitleaks.toml --redact .` |
| Trivy | `docker run --rm -v "$PWD:/repo" -w /repo aquasec/trivy:0.77.0 fs --scanners vuln,misconfig,secret --severity HIGH,CRITICAL --exit-code 1 --disable-telemetry --file-patterns 'pip:requirements/.*\.txt$' .` (the same file pattern as CI, so both Python lock files are scanned) |
| Semgrep | `docker run --rm -v "$PWD:/src" -w /src semgrep/semgrep:1.189.0 semgrep scan --config .semgrep/lease-rag.yml --config p/python --config p/secrets --config p/github-actions --metrics=off --error .` |
| Project Semgrep rule tests | `docker run --rm -v "$PWD:/src" -w /src semgrep/semgrep:1.189.0 semgrep --test --config .semgrep/lease-rag.yml --metrics=off .semgrep/tests/lease-rag.py` |
| Backend quality | `ruff check . && ruff format --check . && mypy && pytest` (Linux, Python 3.12, `requirements/dev.txt`; see `README.md` for the container form) |
| Frontend quality | in `frontend/`: `npm ci && npm run lint && npx tsc --noEmit && npx vitest run && npx vite build && npm audit --audit-level=high` |
| actionlint | `docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:1.7.12` |
| zizmor | `docker run --rm -v "$PWD:/repo" -w /repo ghcr.io/zizmorcore/zizmor:1.33.1 --offline .github/` |

On Git Bash for Windows, prefix with `MSYS_NO_PATHCONV=1` and use `$(pwd -W)` instead of `$PWD`.
No tool is installed globally.

### Pre-commit hooks

`.pre-commit-config.yaml` runs Gitleaks on staged changes, Ruff (lint and format check) on staged
Python files, the docs check, end-of-file and
trailing-whitespace fixers, `check-yaml`, `check-added-large-files` (500 KB), and a hook that
blocks `*.pdf`, `*.ipynb`, and `.env*` files (except `.env.example`) even when added with `git add -f`.
Hook revisions are pinned to commit SHAs. Each developer enables them once per clone:

```sh
pre-commit install
```

Hooks are a fast first line; CI is the authority.

### CodeRabbit CLI (local review only, not a dependency, not in CI)

Approved by the Architect on 2026-12-20, for review only: used once, for the post-merge review of
#29, which CodeRabbit's pull-request review had not covered (HANDOFF §5 P-17).

- Version **1.0.0**, pinned at install (`CODERABBIT_VERSION=1.0.0`). Installed by hand on the
  developer laptop with CodeRabbit's official Windows installer,
  `https://cli.coderabbit.ai/install.ps1`, read before it was run. The installer downloads from
  `https://cli.coderabbit.ai/releases/<version>/` and refuses a binary that is not
  Authenticode-signed by CodeRabbit Inc. The installed binary's signature was verified as valid.
- Not in `requirements/`, not in `package.json`, not in any workflow. CI keeps its own checks;
  the GitHub CodeRabbit app reviews pull requests.
- Sign-in: the project lead signed in through the CLI's browser flow with the existing
  CodeRabbit account; no token is stored in the repository or in any file of it.
- Scope: committed changes of the reviewed range only. No `.env` file or secret was in it;
  `.env.example` holds empty placeholders.
- Licence: proprietary. No separate CLI licence is published; use is governed by CodeRabbit's
  Terms of Service (updated 2026-12-07, https://coderabbit.ai/terms-of-service), a limited right
  of use for internal business purposes; reverse engineering is not allowed. On code sent for
  review, section 3.3 says it stays confidential, is not used to train models, and that the
  third-party model providers keep zero data retention. The terms give no retention period for
  CodeRabbit's own storage. The repository is public, so no confidential code was disclosed;
  contract data must never be in a reviewed range (CLAUDE.md rule 15).

### Updating pinned versions

Dependabot proposes updates for the GitHub Actions, the Python lock files (`/requirements`), the
frontend packages (`/frontend`), and the base image digest in the root `Dockerfile` and `Dockerfile.ingest` (the same pinned base; Python minor and major versions are ignored there, because Python 3.12 is ADR-0011's decision): weekly, grouped, 7-day cooldown, no auto-merge. Everything
else is updated **by hand** — see [§8 Maintenance](#8-maintenance).

## 4. CD design (not implemented)

No deploy workflow exists. CD is blocked on hosting and the secrets manager **[OPEN-12]**, and on
the data-protection answers that gate any real contract leaving the network **[OPEN-7]**.

### Stages

```
build ──▶ scan ──▶ staging ──▶ manual approval ──▶ production
```

1. **Build** — one container image per commit on `main`, built in CI from the reviewed source.
2. **Scan** — Trivy image scan, Syft SBOM, Grype on the SBOM. HIGH/CRITICAL block the release.
3. **Staging** — deploy the exact image by digest; run smoke tests and the security test suite
   (database-security.md §15) against staging with synthetic data.
4. **Manual approval** — a named approver releases to production (GitHub environment protection
   or the hosting platform's equivalent).
5. **Production** — deploy the same digest that passed staging.

### Rules

- **Immutable images.** Deploy by digest (`image@sha256:…`), never by a mutable tag. A tag may be
  added for people, but the deploy references the digest.
- **SBOM per release.** The SBOM is attached to each release and kept with it.
- **Migrations are a separate job**, run before the application rollout, with the migrator
  credentials only ([database-security.md §4](../security/database-security.md#4-database-roles-and-privileges),
  [§12](../security/database-security.md#12-migrations-and-integrity)). The API job never receives
  migrator credentials. Destructive migrations (drop, truncate, type narrowing) need a recorded
  human approval in the PR and a second approval at deploy time.
- **Secrets.** Production secrets come from the secrets manager **[OPEN-12]** at deploy or run
  time, never from GitHub repository secrets. If any CI secret is ever needed (for example a
  registry push token), it lives in a protected GitHub *environment* limited to `main`, not in
  repository secrets, and is never exposed to `pull_request` runs.
- **Credentials for the deploy itself** use short-lived OIDC federation to the hosting platform
  where supported, not long-lived keys.
- **No production data in CI** or staging. Tests use synthetic contracts only.
- **Rollback.** Redeploy the previous known-good digest. Migrations are written expand-then-contract
  so the previous application version still runs on the new schema; a destructive migration is
  only applied after the release that stops using the old structure is stable. Database restore
  follows the backup procedure ([database-security.md §13](../security/database-security.md#13-encryption-backups-and-recovery)),
  which must be tested before go-live.

## 5. Branch protection (applied 2026-12-13)

The repository is **public** ([ADR-0005](../adr/0005-public-repository.md)), so branch protection
is available on any GitHub plan. Applied to `main` by the Architect on 2026-12-13 and verified
read-only (`gh api …/branches/main/protection`):

- Pull request required before merging, with **0 required approvals** (single maintainer: GitHub
  does not let a PR author approve their own PR). The maintainer still reviews every PR before
  merging (CLAUDE.md rule 15).
- Required status check **`ci-summary`**, source GitHub Actions (the job that fails if any other
  job fails, is cancelled, or is skipped unexpectedly); branch must be up to date before merging.
- Conversation resolution required.
- No bypass for administrators.
- Force pushes and branch deletion blocked.

Not enabled, deliberately: required approvals (single maintainer) and signed commits. When a
second maintainer joins, revisit required approvals.

## 6. Cost

The repository is public ([ADR-0005](../adr/0005-public-repository.md)). GitHub-hosted runner
minutes for public repositories are not billed to the account's private-repository quota. Keep
jobs fast anyway: jobs run in parallel on `ubuntu-24.04`, each with a `timeout-minutes` limit, and
superseded PR runs are cancelled; prefer path filters or conditional steps over always-on heavy
scans. If the repository ever becomes private again, the billing block of finding F-09 (Actions
jobs not started because of the account's spending limit) applies again.

## 7. Public repository

The repository is public ([ADR-0005](../adr/0005-public-repository.md)). Consequences for CI:

- **CI logs are public.** No step may print contract data, environment dumps (`env`, `printenv`,
  `set`), runner or host details beyond what the tools print by default, or any file from outside
  the repository checkout.
- Scanners run with redaction where available (Gitleaks `--redact`); findings show file and line,
  not secret values.
- No job reads data from outside the repository, and no job uses secrets; pull requests from forks
  run with a read-only token and, for **all external contributors**, need approval before
  workflows run (GitHub setting, applied 2026-12-13, §9).
- Gitleaks finds secrets, **not** Arabic contract text or personal data in prose. Human review of
  every pull request remains the control for that (CLAUDE.md rule 15).

## 8. Maintenance

Monthly checklist (one `chore/` branch and one PR per update):

1. Check for new releases of: Gitleaks, Trivy, actionlint, zizmor, the Semgrep image, and the
   pre-commit hook revisions (Gitleaks hook, `pre-commit-hooks`). Prefer a release that is at
   least 7 days old (same cooldown as Dependabot).
2. For each CLI binary in `ci.yml`, update the version **and** the SHA-256, taken from the
   release's official checksum file (download it from the official repository; never copy a hash
   from a third-party page).
3. zizmor: update the version and the wheel SHA-256 from PyPI; CI installs it with
   `--require-hashes`.
4. Semgrep: update the image tag **and** the digest (`docker buildx imagetools inspect
   semgrep/semgrep:<version>`); the workflow references the digest.
5. Pre-commit hooks: update the full commit SHA and the `# frozen:` tag comment, verifying that
   the tag resolves to that commit in the official repository.
6. **Never update a pin without verifying it.** Record the version, hash, and how it was verified
   in the PR description. Read the release notes for security advisories and breaking changes.
7. Review and merge Dependabot's grouped PRs (GitHub Actions, Python, frontend) like any other PR
   (no auto-merge). A new package that appears in a lock file is a new dependency: check its
   license before merging.
8. Dockerfile: Dependabot proposes base image digest updates; check that both stages carry the
   same digest (`docker buildx imagetools inspect python:3.12-slim`). Ruff pre-commit hook: keep its revision in step with the Ruff version in
   `requirements/dev.txt`.

## 9. GitHub repository settings (applied 2026-12-13)

Applied by the Architect on 2026-12-13; read back the same day with read-only `gh api` calls.
Malware alerts have no read API and were not independently verified.

| Area | Setting |
|---|---|
| Reporting | Private vulnerability reporting (see `SECURITY.md`) |
| Supply chain | Dependency graph, Dependabot alerts, malware alerts, Dependabot security updates |
| Secrets | Secret scanning with push protection (GitHub side; Gitleaks in CI remains) |
| Code scanning | CodeQL default setup (configured; analyzes nothing until a supported language is present) |
| Actions | Only owner and GitHub-created actions allowed; full-SHA pinning required; approval required for workflows from all external contributors; default workflow token read-only; Actions cannot create or approve pull requests |
| `main` | Branch protection as in §5 |
| Releases | Release immutability |

Deliberately not enabled: AI scanning / agentic autofix (paid credits), required approvals
(single maintainer), signed commits.

Consequence for this workflow: any new third-party action must be both on the allow-list (only
owner and GitHub-created actions today) and pinned to a full commit SHA, or the run fails. Adding
a non-GitHub action needs the allow-list changed on GitHub by the project lead.
