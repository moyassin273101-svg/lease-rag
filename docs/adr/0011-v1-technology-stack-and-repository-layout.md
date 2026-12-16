# 0011 — v1 technology stack and repository layout

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-14 |
| Deciders | Architect (design); project lead (dependency approval by name, P-11) |
| Related | ARCH-6, [ADR-0005](0005-public-repository.md), [ADR-0010](0010-right-sized-scalability.md) |

## Context

Phase 2 creates the repository skeleton that later phases extend. The stack was "planned" until
now (FastAPI, PostgreSQL, pgvector). This ADR fixes the parts the skeleton needs and names what
is deliberately left open. Constraints: CLAUDE.md allows a dependency only when a prompt approves
it by name; the repository is public (ADR-0005); nothing is downloaded from a CDN at run time
(ADR-0010); the user interface is Arabic.

## Decision

### Backend

- **Python 3.12.** FastAPI with Pydantic v2 and pydantic-settings; uvicorn as the server.
- **Dependency locking with pip-tools.** `requirements/runtime.in` and `requirements/dev.in` are
  compiled to `requirements/runtime.txt` and `requirements/dev.txt` with a hash for every package
  (`pip-compile --generate-hashes --allow-unsafe --strip-extras`), on Linux with Python 3.12.
  Installation always uses `pip install --require-hashes`. `pyproject.toml` holds project
  metadata and tool configuration only; it declares no dependencies and no build backend (the
  package is run from `src/`, not built).
- **Quality gates:** Ruff (lint and format), mypy in strict mode for `src/`, pytest with a
  coverage threshold of 85 % for `src/`.
- **Logging:** the standard library `logging` with a JSON formatter. No logging library.
- **Layout:** `src/lease_rag/` with `api/`, `domain/`, `services/`, `tools/`, `ingestion/`,
  `infrastructure/`, `config.py`, `main.py` (architecture §6).

### Frontend

- **React with TypeScript, built by Vite.** ESLint (typescript-eslint, react-hooks) and Vitest
  with Testing Library on jsdom.
- **npm** with `package-lock.json`; installation always uses `npm ci`.
- **RTL-first:** `<html lang="ar" dir="rtl">`, CSS logical properties, and a **system font
  stack**. No font files, no external scripts, no analytics, nothing loaded from a CDN (ADR-0010).
- **ARCH-6 decided: internal web UI.** A React single-page application served as static files by
  the reverse proxy. The API is **same-origin**: the browser calls `/api/...` on the page's own
  origin and the proxy forwards it to the API with the prefix removed. CORS is therefore off by
  default; an explicit allow-list setting exists and is empty.

### Not decided here

The database driver, the migration tool, and whether an ORM is used are decided in **Phase 3**.
Authentication (OPEN-14), the language model and embedding model (ARCH-2, ARCH-4), and hosting
(OPEN-12) keep their own decisions.

### Approved dependencies (P-11)

Versions are the ones locked on 2026-12-14. Licenses were read from the package metadata on PyPI
and the npm registry.

| Package | Version | Use | License |
|---|---|---|---|
| fastapi | 0.168.0 | Backend runtime | MIT |
| uvicorn (`standard` extra) | 0.56.0 | Backend runtime | BSD-3-Clause |
| pydantic | 2.14.4 | Backend runtime | MIT |
| pydantic-settings | 2.16.4 | Backend runtime | MIT |
| pytest | 9.2.0 | Backend dev | MIT |
| pytest-cov | 7.1.0 | Backend dev | MIT |
| httpx | 0.29.0 | Backend dev (test client) | BSD-3-Clause |
| ruff | 0.17.7 | Backend dev | MIT |
| mypy | 2.4.1 | Backend dev | MIT |
| pip-tools | 7.7.0 | Backend dev (locking) | BSD-3-Clause |
| react, react-dom | 19.3.1 | Frontend runtime | MIT |
| typescript | 6.0.3 | Frontend dev | Apache-2.0 |
| vite | 8.4.2 | Frontend dev | MIT |
| @vitejs/plugin-react | 6.3.1 | Frontend dev | MIT |
| vitest | 5.1.2 | Frontend dev | MIT |
| @testing-library/react | 16.3.3 | Frontend dev | MIT |
| @testing-library/jest-dom | 8.0.0 | Frontend dev | MIT |
| jsdom | 31.3.0 | Frontend dev | MIT |
| eslint | 10.17.0 | Frontend dev | MIT |
| typescript-eslint | 8.75.0 | Frontend dev | MIT |
| eslint-plugin-react-hooks | 7.1.1 | Frontend dev | MIT |
| @types/react | 19.3.3 | Frontend dev — approved by the project lead on 2026-12-14 (React ships no type definitions) | MIT |
| @types/react-dom | 19.3.0 | Frontend dev — approved on 2026-12-14, same reason | MIT |
| @testing-library/dom | 10.4.2 | Frontend dev — approved on 2026-12-14 (required peer of @testing-library/react) | MIT |
| actions/setup-node | v7.2.0 | CI (GitHub-owned action, pinned by commit SHA) | MIT |

Transitive dependencies (installed because the packages above need them):

- **Python, runtime image:** all permissive (MIT, BSD-3-Clause, Apache-2.0, PSF-2.0).
- **Python, development only:** `certifi` and `pathspec` are MPL-2.0 (weak, file-level copyleft).
  They are used unmodified and are not in the runtime image.
- **Frontend, development only:** `lightningcss` (and its platform builds) is MPL-2.0, used
  unmodified as a build tool; `caniuse-lite` is CC-BY-4.0 (browser data). Neither is part of the
  built bundle. Everything else is MIT, ISC, Apache-2.0, BSD, or BlueOak-1.0.0.

## Consequences

- A new dependency still needs approval by name; the lock files make any change visible in review.
- The lock files target Linux and Python 3.12 (CI and the container image). On another platform a
  developer runs the backend checks in a Python 3.12 container (README.md).
- `starlette.testclient` announces that it will move from httpx to another client library. Only
  httpx is approved, so the warning is filtered in `pyproject.toml`; switching needs approval.
- The interactive API documentation pages (Swagger UI, ReDoc) load scripts from a CDN and are not
  offered. A development-only setting serves the OpenAPI schema itself.
- The reverse proxy that serves the frontend and forwards `/api` is part of hosting (OPEN-12). It
  must send the frontend's own security headers; the API sets its headers itself.
- CLAUDE.md names Phase 2 as the current phase. Until Phase 3: no PostgreSQL server, database
  infrastructure, or authorization code.

## Addendum — Phase 3a (P-12, 2026-12-14)

The parts this ADR left to Phase 3 ("database driver, migrations, ORM") are decided as follows.
Approved by name in P-12; nothing else was added.

| Item | Version | Use | License |
|---|---|---|---|
| asyncpg | 0.32.0 (locked with hashes in `requirements/runtime.txt`) | The only database driver: API pool, migration runner, development seed, purge job | Apache-2.0 |
| `pgvector/pgvector:pg17` (container image, pinned by digest in `compose.yaml`) | PostgreSQL 17.12, pgvector 1.0.0, Debian 13 | Local development database; the same image in CI | PostgreSQL License (PostgreSQL and pgvector); Debian base under its own licenses; not redistributed |

- **No ORM, no SQLAlchemy, no Alembic.** Queries are constant SQL strings with bind parameters;
  the schema is plain numbered SQL files in `migrations/`, applied by a small runner in the
  repository (`lease_rag.infrastructure.migrate`: checksums, one transaction per file, destructive
  statements refused unless the file is named `*.destructive.sql`).
- **No password-hashing library.** The development login has no passwords; production
  authentication is OIDC ([ADR-0012](0012-authentication.md)).
- asyncpg publishes no type information; mypy is told so for that one package
  (`pyproject.toml`), and the data layer keeps asyncpg objects behind typed functions.
- The last consequence above is superseded: `CLAUDE.md` names Phase 3a, and a local development
  database exists ([docs/design/phase3a-plan.md](../design/phase3a-plan.md)).

## Addendum — Phase 4 (P-14, 2026-12-15)

Ingestion and the synthetic contract generator. Approved by name in P-14; licenses read from each
package's metadata and license file in the locked version. Nothing else was added.

| Item | Version | Where | Use | License |
|---|---|---|---|---|
| pypdf | 7.4.0 | `requirements/ingest.txt` | Stage A0: structure checks, page count | BSD-3-Clause |
| pypdfium2 | 5.15.2 | `requirements/ingest.txt` | Stage A1: page count, rendering pages for OCR (bundles the PDFium binary) | BSD-3-Clause or Apache-2.0; PDFium and its bundled libraries under BSD-style, Apache-2.0, MIT, and similar permissive licenses (listed in the wheel) |
| pdfminer.six | 20260107 | `requirements/ingest.txt` | Stage A1: text layer | MIT |
| Tesseract | 5.5.0 with `tessdata_fast` 4.1.0 `ara`, `eng` (Debian 13 packages `tesseract-ocr`, `tesseract-ocr-ara`, `tesseract-ocr-eng`) | `Dockerfile.ingest`, installed at build time | Stage A2: OCR, called as a program | Apache-2.0 |
| reportlab | 5.1.3 | `requirements/dev.txt` only | Synthetic generator: text-layer PDFs | BSD-3-Clause |
| arabic-reshaper | 3.1.0 | `requirements/dev.txt` only | Synthetic generator: letter shaping | MIT |
| Amiri Regular (font file) | 1.001, from Debian's `fonts-hosny-amiri` | `src/lease_rag/dev/fonts/`, with `OFL.txt` | Synthetic generator | SIL Open Font License 1.1 |

Packages these pull in (not chosen by us, locked with hashes):

| Package | Version | Pulled by | In the ingestion image | License |
|---|---|---|---|---|
| cryptography | 51.0.1 | pdfminer.six | yes | Apache-2.0 or BSD-3-Clause |
| cffi | 2.1.1 | cryptography | yes | MIT-0 |
| pycparser | 3.12 | cffi | yes | BSD-3-Clause |
| charset-normalizer | 3.5.3 | pdfminer.six | yes | MIT |
| pillow | 13.0.0 | reportlab | **no** (development and tests only) | MIT-CMU |

- **Two lock files for two images.** `requirements/ingest.txt` is the runtime set plus the three
  PDF libraries and is installed only in `Dockerfile.ingest`; the API image still installs
  `requirements/runtime.txt` and contains no PDF parser. `requirements/dev.txt` includes both.
- **No image library in the sandboxes.** Stage A1 writes the grayscale page image for OCR with the
  standard library (`zlib`, `struct`); Pillow is used only by the synthetic generator.
- **No `python-bidi`** (LGPL): reading order is the repository's own repair routine (spike §14).
- pypdfium2, reportlab, and arabic-reshaper publish no type information; mypy is told so for
  those packages (`pyproject.toml`).
- Both Dockerfiles carry the same pinned base image; Dependabot's `docker` entry updates them
  together and ignores Python minor and major versions (3.12 is this ADR's decision).
