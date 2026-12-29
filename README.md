# Lease-RAG

An internal system for asking questions, in Arabic, about a company's lease contracts and getting
answers with citations to the contract pages they come from.

**Status: Phase 3a — database and authorization.** There is a PostgreSQL database (with
pgvector) whose row-level security decides which contracts a user sees, a FastAPI application
with a **development-only** login and the first two contract endpoints, and a React page that
lists the signed-in user's contracts. The data is synthetic. There is no production login, no
language model, and no ingestion yet.

**This repository is public and contains no contract data.** Never add real contracts, extracted
text, names, ID numbers, or any personal data — not in code, tests, fixtures, documents, issues,
or pull requests. Tests use made-up data only. To report a security problem, see
[SECURITY.md](SECURITY.md).

## Where things are

| Path | Content |
|---|---|
| `src/lease_rag/` | Backend (FastAPI). `api/` is the HTTP layer, `services/` authentication, `infrastructure/` database access and the command-line jobs, `dev/` the synthetic development data |
| `migrations/` | Database schema as numbered SQL files, applied by `python -m lease_rag.infrastructure.migrate` |
| `compose.yaml`, `docker/postgres/` | Local PostgreSQL 17 with pgvector, and the script that creates its roles |
| `scripts/dev/` | `init-env` (generates local development credentials) |
| `tests/unit/` | Backend tests that need no database (pytest) |
| `tests/db/` | Backend tests on a real PostgreSQL, connected as the runtime role |
| `frontend/` | Web UI (React, TypeScript, Vite), right-to-left, system fonts |
| `requirements/` | Python dependencies: `*.in` (what we ask for) and `*.txt` (locked, with hashes) |
| `.semgrep/` | Project security rules and their tests |
| `docs/` | Architecture, security design, decisions (`docs/adr/`), CI design |
| `CLAUDE.md`, `HANDOFF.md` | Working rules and current state for the people and agents building this |

Start with [the architecture and build plan](docs/architecture/architecture-and-build-plan.md) and
[ADR-0011](docs/adr/0011-v1-technology-stack-and-repository-layout.md) (technology stack).

## Run it locally

Needs Docker (Docker Desktop on Windows) and Node.js 24. Everything below is for a developer
machine: generated throw-away credentials, no TLS, synthetic data, and a login without
passwords that the application refuses to start with anywhere but in development.

**1. Credentials.** Generates `.env.dev` (git-ignored) with random passwords. It never
overwrites an existing file.

```sh
sh scripts/dev/init-env.sh          # Linux, macOS, Git Bash
```

```powershell
.\scripts\dev\init-env.ps1          # Windows PowerShell
```

**2. Database, schema, data, API.** The same commands in every shell:

```sh
docker compose --env-file .env.dev up -d --wait db
docker compose --env-file .env.dev run --rm migrate
docker compose --env-file .env.dev run --rm seed
docker compose --env-file .env.dev --profile api up -d --build api worker
```

- `db` is PostgreSQL 17 with pgvector, reachable on `127.0.0.1:5432` only. On its first start it
  creates the roles; the passwords of `.env.dev` are stored in the database at that moment.
- `migrate` applies `migrations/` as `lease_migrator`. Run it again after pulling new migrations.
- A database that held ingested contracts **before** migration 0022 needs one more step after
  `migrate` (a new database does not):
  `docker compose --env-file .env.dev run --rm migrate python -m lease_rag.infrastructure.backfill_search_text`.
  It fills missing search text and records each contract's current version; it can be repeated.
  Keep the loader (`--profile ingest`) stopped from before `migrate` until this step has finished:
  a job that finishes in between could make an older version current, and the step then leaves
  that contract as it is. Page text source and OCR confidence of a version that had more than
  one run before 0022 may still describe its first run; re-process that version to rewrite them
  (docs/design/phase5b-plan.md section 12).
- `seed` writes the synthetic users, cities, and contracts. It runs only with
  `LEASE_ENVIRONMENT=development` and can be repeated.
- `api` listens on `127.0.0.1:8000` and connects as `lease_app`, the runtime role. It never
  receives the superuser, owner, or migrator password.
- `worker` is the maintenance worker: every 5 minutes (`LEASE_PURGE_INTERVAL_SECONDS`) it deletes
  expired sessions, rate-limit counters, and failed-login rows as `lease_maint`, after writing one
  audit row per account and 15-minute window of failed logins. It logs counts only.

Check it: `curl -i http://127.0.0.1:8000/health/ready` answers `200` when the API reaches the
database.

**3. The page.**

```sh
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173 and pick a user:

| User | Sees |
|---|---|
| Rent manager (dev) | All ten contracts, including the unassigned and the archived one; holds `contract:read_all` (OPEN-16), so every read outside its own cities is audited |
| Read-all reader (dev) | All ten contracts (kept separate for the tests) |
| City user A (dev) | Riyadh and Jeddah: five contracts |
| City user B (dev) | Dammam: two contracts |
| No-city user (dev) | Nothing |
| Inactive user (dev) | Cannot sign in |

**Other commands**

```sh
docker compose --env-file .env.dev run --rm purge       # one purge run now (the worker does it every 5 min)
docker compose --env-file .env.dev --profile api down   # stop; the data stays in the volume
docker compose --env-file .env.dev --profile api down -v   # stop and delete the database
```

**Administration (Phase 5b).** The rent manager confirms the city and the contract number of a
waiting contract in one step (`GET /admin/pending`, `POST /admin/pending/{id}/confirm`), sees the
document versions whose processing needs attention (`GET /admin/needs-attention`), and manages
cities (`/admin/cities`) and the cities and active flag of existing users (`/admin/users`; no user
is created here). Every change is checked and audited by a database function. A contract's
`status` (`active`, `expired`, `renewed`) is derived, never set by hand. Shapes:
[docs/design/frontend-api-needs.md](docs/design/frontend-api-needs.md).

**Search at target size (development only).** `python -m lease_rag.dev.loadgen` fills a
**separate, disposable** development database (migrated and seeded) with 1,000 synthetic contracts
and 50,000 passages; `python -m lease_rag.dev.measure_search` prints p50/p95 of `POST /search` and
of the search statement for a city user and a read-all user. Both refuse to run outside
`LEASE_ENVIRONMENT=development`. Results: [docs/design/phase5b-plan.md](docs/design/phase5b-plan.md)
section 14.

**Ingestion (Phase 4, synthetic contracts only).** Three sandbox containers read the PDF (A0:
structure checks; A1: text layer; A2: OCR with Tesseract) without network access, credentials, or
a writable root file system; the loader writes pages, fields, and chunks as `lease_ingest`, which
reaches a contract only while it holds that contract's job.

```sh
docker compose --env-file .env.dev --profile ingest up -d --build stage-a0 stage-a1 stage-a2 loader
docker compose --env-file .env.dev run --rm register --item dev:first /input/syn-001-text.pdf --item dev:second /input/syn-003-scanned.pdf
docker compose --env-file .env.dev --profile ingest logs -f loader     # job IDs and result codes only
```

- `register` stands in for the folder sync (Phase 4b). It runs only in development, connects as
  `lease_fetch` (which can call `ingest.enqueue_document` and nothing else), and reads files from
  `tests/fixtures/synthetic` (set `LEASE_REGISTER_INPUT` to another folder of **synthetic** files).
  The PDFs there are generated, not committed (`.gitignore` refuses every PDF): running the
  tests writes them, and so does the generator command below with
  `--out tests/fixtures/synthetic --count 4 --seed 7 --scanned-every 3`.
  Every file needs `--item ID` before it: the stable ID of its source item. The tool takes no
  identity from a file name. A file under a new item ID becomes a new contract. A new version
  of an existing item is registered with
  `--item ID --replaces-etag ETAG FILE`, where `ETAG` is the eTag of the version registered
  last (in development the first 32 hex digits of that file's SHA-256:
  `sha256sum FILE | cut -c1-32`).
  It prints `new_contract`, `new_version`, or `duplicate` per file; `rejected:item_conflict`
  when the item ID exists and no matching `--replaces-etag` was given (or the item is unknown),
  and `rejected:too_large` for a file over 20 MiB. A refused file is not registered.
- A new version becomes the contract's **current** version only when it was loaded and has
  searchable text. Until then, and when its job fails, search and the contract page keep using
  the version before it and say that a newer version is pending.
- The loader and `register` are on a compose network without a route out (`ingest-db`,
  `internal: true`): they reach the database and nothing else (ADR-0007).
- The contracts of the development seed (`SYN-…`) have no stored PDF. A re-processing request
  for one of them ends as a dead job with `stored_file_missing`; re-process registered files.
- A registered contract starts in the reserved "unassigned" city with a provisional number
  (`DOC-…`); the city found in the text is a suggestion for the administrator, never applied.
- More synthetic contracts (needs the development requirements, Linux, Python 3.12):
  `LEASE_ENVIRONMENT=development PYTHONPATH=src python -m lease_rag.dev.synthetic --out <folder> --count 12`.
- `sh scripts/ci/ingest_smoke.sh` runs the whole path once and checks the sandboxes' isolation.

**Keyword search (Phase 5a).** `POST /api/search` with a JSON body `{"query": "...", "limit": 10}`
returns the best-matching passages of the contracts the caller may read (contract number, city,
page, snippet, highlight offsets). The query is never in the URL and is not logged. It needs
`contract:read` and has its own limit (`LEASE_RATE_LIMIT_SEARCH_PER_MINUTE`, 30). Chunks loaded
before migration 0020 have no search text: recreate the development database (above).
Registering the same files again does **not** help (the answer is `duplicate` and nothing is
loaded); a re-processing request (`authz.request_reprocess`) does write new chunks with search
text, but no endpoint calls it yet.

Recall on synthetic contracts (ingests 12 contracts, takes a few minutes). No compose service
runs it; it needs the same environment as "The API without Docker" below (Linux, Python 3.12,
`requirements/dev.txt`) plus Tesseract with the `ara` and `eng` models, and the database port
reachable. Use a development database that serves **only the evaluation**: recreate it
(above), migrate and seed, and register nothing else. The ingestion queue belongs to the
database, and the compose loader's store is a volume this command cannot write, so the
evaluation keeps its originals in a directory of its own (`<store>`, keep it as long as the
database) and refuses to start when the database holds registered contracts that are not its
own. That check compares contract numbers, not document versions: another file registered
under the name of an evaluation file becomes a version of an evaluation contract and is not
noticed, so the rule above (register nothing else) still stands. Stop the compose loader and sandboxes first, by name, so the database keeps running:
`docker compose --env-file .env.dev --profile ingest stop loader stage-a0 stage-a1 stage-a2`.
The evaluation runs the Stage A steps as local processes **without** the containers'
isolation: synthetic files only. Its contracts stay in the database (unassigned city); it
reports no recall unless all its contracts are loaded.

```sh
set -a && . ./.env.dev && set +a && mkdir -p <store>
LEASE_ENVIRONMENT=development LEASE_DEV_AUTH=true LEASE_SESSION_COOKIE_SECURE=false \
LEASE_DB_HOST=127.0.0.1 LEASE_DB_SSLMODE=disable LEASE_STORE_DIR=<store> PYTHONPATH=src \
  python -m lease_rag.dev.evaluation --misses
```

`LEASE_LLM_PROVIDER` is `none`; `fake` (development and tests only) selects an in-process
provider without any model. There is no hosted provider.

Real contracts must not be registered: the repository, the fixtures, and this database hold
synthetic data only (CLAUDE.md rule 15, OPEN-7).

**First administrator** (the bootstrap tool, connects as `lease_bootstrap`). The seed already
creates the development administrator, so here the tool answers `rejected:administrator_exists`;
on an empty database it creates the first one. It prints result codes only:

```sh
docker compose --env-file .env.dev run --rm bootstrap administrator --email admin@example.invalid --display-name "First administrator"
docker compose --env-file .env.dev run --rm bootstrap grant-read-all --email admin@example.invalid
```

`grant-read-all` is the only way to grant `contract:read_all`, and only to the administrator.
The production procedure is in
[database-security.md](docs/security/database-security.md#implementation-status-phase-3b).

**Upgrading from Phase 3a or 3b.** Phase 3b added database logins (`lease_ingest`,
`lease_bootstrap`) and Phase 4 gives `lease_fetch` a password; the database sets these only on
its first start. An existing development database must be recreated **once**. `docker compose
... down -v` does not work with an old `.env.dev` (the new `compose.yaml` refuses to run without
the new passwords), so remove the project's containers and volumes with Docker itself:

```sh
docker rm -f $(docker ps -aq --filter label=com.docker.compose.project=lease-rag)
docker volume rm lease-rag_lease-rag-pgdata lease-rag_lease-rag-store lease-rag_lease-rag-scratch
docker volume ls -q --filter name=lease-rag_    # must print nothing before you go on
```

(A volume that does not exist yet gives "no such volume"; that is fine.) Then delete `.env.dev`
and begin again at step 1. All data in that database is synthetic and is seeded again.

To start over, delete the volume (`down -v`) **and** `.env.dev`, then begin at step 1: the
passwords in a new `.env.dev` do not match an old database.

**Upgrading to Phase 6 (P-16, local embeddings).** Run `scripts/dev/init-env.sh` (or `.ps1`)
once more: it adds `LEASE_EMBEDDER_KEY` to `.env.dev` and changes nothing else. The `api` and
`ingest` profiles now start the `embedder` service (image `lease-rag-embedder:local`, built from
`Dockerfile.embedder`; the first build downloads PyTorch for CPU and the model, about 0.7 GB, and
verifies every model file against `embedder/model.lock`). It has no published port and no route
out. The upgrade, in this order (the loader stays stopped from before `migrate` until both
backfills have finished; the images are rebuilt first, since they carry the migrations and the
backfill modules). The commands are joined with `&&`, so the loader starts again only if every
step before it succeeded. The search-text backfill records each contract's current version, which
the embedding backfill reads; it can be repeated and does nothing on a database created at 0022 or
later:

```sh
docker compose --env-file .env.dev --profile ingest stop loader &&
docker compose --env-file .env.dev --profile api build migrate embedder &&
docker compose --env-file .env.dev run --rm migrate &&
docker compose --env-file .env.dev run --rm migrate python -m lease_rag.infrastructure.backfill_search_text &&
docker compose --env-file .env.dev --profile api run --rm backfill-embeddings &&
docker compose --env-file .env.dev --profile ingest up -d --build stage-a0 stage-a1 stage-a2 loader
```

The `backfill-embeddings` tool service (profile `tools`) runs
`python -m lease_rag.infrastructure.backfill_embeddings` with the migration login, on the `embed`
network, with the embedder settings of `compose.yaml`; it starts the `embedder` first.

**Upgrading to P-23 (uploads).** Migration 0037 gives rights to a new database login,
`lease_mover` (it scans an uploaded file and moves it into the store), which a database created
before it does not have. Without recreating the database, in this order:

```sh
sh scripts/dev/init-env.sh                              # adds LEASE_DB_MOVER_PASSWORD to .env.dev
docker compose --env-file .env.dev up -d db             # the container gets the new variable
sh scripts/dev/add-mover-role.sh lease-rag              # creates the two roles, as the superuser
docker compose --env-file .env.dev build migrate &&
docker compose --env-file .env.dev run --rm migrate
```

`add-mover-role.sh` makes the same roles with the same settings as
`docker/postgres/initdb/10-bootstrap.sh` does on a new database, and can be run again.

**Uploads in development run without a malware scan.** `init-env` writes
`LEASE_UPLOAD_SCAN=off` into `.env.dev`: the `mover` service (profile `ingest`) then copies
uploaded files into the store unscanned and every audit row says `skipped`. The mover refuses
that setting outside `LEASE_ENVIRONMENT=development`. The `clamd` service (profile `scan`) is
declared but has never been run (F-140): no real contract is uploaded before it has.

**The API without Docker** (Linux, Python 3.12; the lock files target that platform):

```sh
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements/dev.txt
set -a && . ./.env.dev && set +a
LEASE_ENVIRONMENT=development LEASE_DEV_AUTH=true LEASE_SESSION_COOKIE_SECURE=false \
LEASE_DB_HOST=127.0.0.1 LEASE_DB_SSLMODE=disable \
LEASE_TRUSTED_ORIGINS='["http://127.0.0.1:5173"]' PYTHONPATH=src \
  uvicorn lease_rag.main:create_app --factory --no-access-log --ws none --port 8000
```

`--no-access-log` and `--ws none` are part of the command on purpose: the server's own access log
and its WebSocket handshake would write request query strings to the log. The application writes
its own access line (path only) and has no WebSocket endpoint.

Settings are environment variables with the `LEASE_` prefix; `.env.example` lists them. The
application does not read a `.env` file by itself. Without `LEASE_DB_HOST` the API starts with the
health endpoints only.

**Password login (P-18, interim).** With `LEASE_PASSWORD_LOGIN=true` the API serves
`POST /api/auth/login` and `POST /api/auth/password`, and the development login is not mounted.
An administrator gives a user a temporary password with
`docker compose --env-file .env.dev run --rm bootstrap set-password --email <address> --login-name <name>`
(it prints the password once, to the terminal only) or with `POST /api/admin/users/{id}/password`.
The user must change it at first sign-in. Plan: `docs/design/p18-password-login-plan.md`.

## How the page reaches the API

The page calls the API on its own origin under `/api`. The development server forwards `/api` to
the backend on port 8000 and removes the prefix (change the target with `LEASE_DEV_API_TARGET`);
in production the reverse proxy does the same. The session cookie is `HttpOnly`,
`SameSite=Strict`, and limited to `/api`; a request that changes something is accepted only from
an origin listed in `LEASE_TRUSTED_ORIGINS`.

## Run the checks

Backend (Linux, Python 3.12, inside the virtual environment):

```sh
ruff check . && ruff format --check . && mypy && pytest
```

`pytest` runs the unit tests and, when it is told where the database is, the database tests
(`tests/db/`). They need the local database of "Run it locally", migrated and seeded, and connect
to it as `lease_app`; a helper deletes sessions and grants and puts the seeded data back after
every test. They therefore **refuse to run** unless the database is marked as a test database,
once, by the PostgreSQL superuser (`sh scripts/dev/mark-test-db.sh <compose-project>`). Never mark
a database you want to keep, such as a demo (see "Run a demo"). Without `LEASE_DB_HOST` they are
skipped, and the coverage threshold is then not reached.

```sh
sh scripts/dev/mark-test-db.sh lease-rag      # once, for the test database of "Run it locally"
set -a && . ./.env.dev && set +a
LEASE_DB_HOST=127.0.0.1 pytest
```

## Run a demo

A demo gets **its own compose project and database**, so no test can touch it: the database tests
wipe sessions after every test, and anyone signed in to a demo on that database is sent back to
the login page at every click. Do not mark a demo database as a test database, and never run
`pytest` against it.

```sh
docker compose -p lease-rag-demo --env-file .env.dev up --detach --wait db
docker compose -p lease-rag-demo --env-file .env.dev run --rm migrate
docker compose -p lease-rag-demo --env-file .env.dev run --rm seed
docker compose -p lease-rag-demo --env-file .env.dev --profile api up --detach --wait api
docker compose -p lease-rag-demo --env-file .env.dev --profile api run --rm backfill-embeddings
cd frontend && npm run dev
```

Open **http://127.0.0.1:5173** (http://localhost:5173 works too; both are trusted origins in
development only). Stop it from the repository root (`npm run dev` left you in `frontend`):

```sh
cd ..
docker compose -p lease-rag-demo --env-file .env.dev --profile api down
```

A demo and the stack of "Run it locally" both bind `127.0.0.1:5432` (database) and
`127.0.0.1:8000` (API) by default. Either stop the other stack first, or give the demo its own
host ports: put `LEASE_DB_PORT=55433` and `LEASE_API_PORT=8001` in front of **every** demo
`docker compose` command above, and start the page with
`LEASE_DEV_API_TARGET=http://127.0.0.1:8001 npm run dev`.

### Demo contracts with cities (P-19, F-132)

The seed holds only the fixed SYN-nnnn contracts. To give city users and the agentic chat
realistic contracts (rents, dates, renewals), ingest the synthetic set into the **demo** database
after the seed, before starting the API:

```sh
LEASE_ENVIRONMENT=development PYTHONPATH=src python -m lease_rag.dev.demo_corpus --count 40
```

Run it where the database, the embedder and `LEASE_STORE_DIR` (the store the loader reads) are
reachable, with the same `LEASE_DB_*` and `LEASE_EMBEDDER_*` values as the stack (for example in a
container on the demo compose network, `LEASE_DB_HOST=db`). It generates the PDFs, ingests them
and then, as the seeded administrator, confirms each contract with its city through the normal
confirmation path, which audits every assignment. It ends with
`confirmed with their cities: N of 40`.

- It **refuses a marked test database** (`lease.test_database=on`) and exits with status 2; it
  runs in development only.
- It refuses a database that already holds other registered documents; start from a fresh demo
  volume.
- Do not start the compose loader at the same time: the command waits for its own documents.
- Run it as the user the store belongs to, never as root. In a container that mounts the
  compose volume `lease-rag-store` add `--user 10001:10001`, and start the stack's loader once
  before, so that the volume is created with that owner. A plain container runs as root and
  leaves files that the loader cannot read; the command, `register` and the evaluation
  therefore refuse to write the store as root or as any user other than its owner (F-147).

On **Windows**, always use the container form below: the lock files are compiled for Linux and
Python 3.12, so `pip install --require-hashes` on Windows is not supported. In Git Bash, prefix the
command with `MSYS_NO_PATHCONV=1` and write `"$(pwd -W)"` instead of `"$PWD"`.

The same, in a container, from any platform (`--network` and `--env-file` connect it to the
local database; the network is named after the checkout folder):

```sh
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/repo" -w /repo \
  --network lease-rag_default --env-file .env.dev -e LEASE_DB_HOST=db python:3.12-slim sh -c \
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
  then the same for `ingest`, then for `dev` — in this order, because each file is a constraint
  of the next), and commit all three lock files.
- The embedder (`requirements/embedder.in`, P-16) is locked with uv, which reads the hashes from
  the indexes instead of downloading every PyTorch wheel:
  `uv pip compile requirements/embedder.in --generate-hashes --python-version 3.12 --python-platform x86_64-manylinux_2_28 --index-strategy unsafe-best-match --emit-index-url -o requirements/embedder.txt`.
- Frontend: `npm install --save-exact <package>` in `frontend/`, and commit `package.json` and
  `package-lock.json`.

## Contributing

Every change goes on its own branch and reaches `main` only through a reviewed pull request with
green checks. See `CLAUDE.md` for the rules.
