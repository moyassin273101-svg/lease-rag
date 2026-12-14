# Lease-RAG

An internal system for asking questions, in Arabic, about a company's lease contracts and getting
answers with citations to the contract pages they come from.

**Status: Phase 2 — repository skeleton.** There is a FastAPI application with health endpoints
and a React shell. There is no database, no login, no language model, and no ingestion yet.

**This repository is public and contains no contract data.** Never add real contracts, extracted
text, names, ID numbers, or any personal data — not in code, tests, fixtures, documents, issues,
or pull requests. Tests use made-up data only. To report a security problem, see
[SECURITY.md](SECURITY.md).

## Where things are

| Path | Content |
|---|---|
| `src/lease_rag/` | Backend (FastAPI). `api/` is the HTTP layer; the other packages are empty until their phase |
| `tests/unit/` | Backend tests (pytest) |
| `frontend/` | Web UI (React, TypeScript, Vite), right-to-left, system fonts |
| `requirements/` | Python dependencies: `*.in` (what we ask for) and `*.txt` (locked, with hashes) |
| `.semgrep/` | Project security rules and their tests |
| `docs/` | Architecture, security design, decisions (`docs/adr/`), CI design |
| `CLAUDE.md`, `HANDOFF.md` | Working rules and current state for the people and agents building this |

Start with [the architecture and build plan](docs/architecture/architecture-and-build-plan.md) and
[ADR-0011](docs/adr/0011-v1-technology-stack-and-repository-layout.md) (technology stack).

## Run the backend

The dependency lock files target Linux and Python 3.12. On Linux with Python 3.12:

```sh
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements/dev.txt
LEASE_ENVIRONMENT=development PYTHONPATH=src \
  uvicorn lease_rag.main:create_app --factory --no-access-log --ws none --port 8000
```

`--no-access-log` and `--ws none` are part of the command on purpose: the server's own access log
and its WebSocket handshake would write request query strings to the log. The application writes
its own access line (path only) and has no WebSocket endpoint.

On Windows or macOS, use the container image instead (needs Docker):

```sh
docker build -t lease-rag-api .
docker run --rm -p 127.0.0.1:8000:8000 -e LEASE_ENVIRONMENT=development lease-rag-api
```

Check it: `curl -i http://127.0.0.1:8000/health/live`

Settings are environment variables with the `LEASE_` prefix; `.env.example` lists them. The
application does not read a `.env` file by itself.

## Run the frontend

Needs Node.js 24.

```sh
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173. The page calls `/api/health/live`; the development server forwards
`/api` to the backend on port 8000 (change the target with `LEASE_DEV_API_TARGET`). The status
indicator in the header shows whether the backend answered.

## Run the checks

Backend (Linux, Python 3.12, inside the virtual environment):

```sh
ruff check . && ruff format --check . && mypy && pytest
```

On **Windows**, always use the container form below: the lock files are compiled for Linux and
Python 3.12, so `pip install --require-hashes` on Windows is not supported. In Git Bash, prefix the
command with `MSYS_NO_PATHCONV=1` and write `"$(pwd -W)"` instead of `"$PWD"`.

The same, in a container, from any platform:

```sh
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/repo" -w /repo python:3.12-slim sh -c \
  "python -m venv /tmp/venv && . /tmp/venv/bin/activate && pip install -q --require-hashes -r requirements/dev.txt && ruff check . && ruff format --check . && mypy && pytest"
```

`--user "$(id -u):$(id -g)"` runs the checks with your own user and group, so the cache folders
they create in the checkout (`.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `.coverage`) belong to
you and not to root; `HOME=/tmp` and the virtual environment under `/tmp` give that user a
writable place inside the container. This matters on Linux. Docker Desktop on Windows and macOS
is not affected by root-owned files: there the two options `--user …` and `-e HOME=/tmp` can be
left out.

If cache folders from an earlier run as another user are still in the checkout, mypy stops with
"attempt to write a readonly database" and pytest with a cache permission error: delete
`.mypy_cache`, `.pytest_cache`, and `.ruff_cache` (with `sudo` if needed) and run again.

Frontend:

```sh
cd frontend
npm run lint && npx tsc --noEmit && npx vitest run && npx vite build && npm audit --audit-level=high
```

On **Windows**, Vitest fails with "failed to find the current suite" when the terminal's working
directory is spelled with a lower-case drive letter (`c:\...`). Start it from a path with an
upper-case drive letter, for example in PowerShell: `Set-Location C:\path\to\lease-rag\frontend`.
CI (Linux) is not affected.

Security scanners, the documentation check, and the project Semgrep rules: see
[docs/devsecops/ci-cd.md](docs/devsecops/ci-cd.md#3-running-the-checks-locally). Continuous
integration runs all of them on every pull request.

## Changing dependencies

A dependency is added only after it has been approved by name (CLAUDE.md). Then:

- Python: edit `requirements/*.in`, recompile on Linux with Python 3.12
  (`pip-compile --generate-hashes --allow-unsafe --strip-extras -o requirements/runtime.txt requirements/runtime.in`,
  then the same for `dev`), and commit both files.
- Frontend: `npm install --save-exact <package>` in `frontend/`, and commit `package.json` and
  `package-lock.json`.

## Contributing

Every change goes on its own branch and reaches `main` only through a reviewed pull request with
green checks. See `CLAUDE.md` for the rules.
