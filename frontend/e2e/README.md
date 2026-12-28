# End-to-end checks (Playwright)

Browser checks of the frontend against the **local development stack** with the synthetic
development seed. Not part of CI.

## Prerequisites

1. The development stack runs as the repository README describes (`db`, `migrate`, `seed`, `api`).
   The API listens on `127.0.0.1:8000`.
2. Chromium for Playwright: `npx playwright install chromium` (no system packages, no admin rights).
3. The Vite dev server: `npm run dev` (port 5173). The suite does not start it.

## Users

The development login has **no passwords** (ADR-0012): a user is chosen by user name. The suite
reads the user names from environment variables, so no account name is fixed in the code:

| Variable | Development seed user | Used for |
|---|---|---|
| `E2E_USER_A` | `city_a` (Riyadh, Jeddah) | most scenarios |
| `E2E_USER_B` | `city_b` (Dammam) | the cross-city (IDOR) scenario |
| `E2E_ADMIN` | `admin` | admin menu and tabs |
| `E2E_INACTIVE` | `inactive` | the single failed login |

`E2E_PASS_A`, `E2E_PASS_B`, and `E2E_ADMIN_PASS` are not used: the development login takes no
password. A real login (ADR-0012) will need them, and they must then come from the environment
only, never from a file. A test whose variable is unset is skipped with the variable's name.

```sh
E2E_USER_A=city_a E2E_USER_B=city_b E2E_ADMIN=admin E2E_INACTIVE=inactive npm run test:e2e
```

## Search

Scenario 6 checks the real `POST /api/search`. On a development stack without the endpoint
(main before PR #17) it answers 404 or 405 and the scenario is skipped with that reason.

The seed (`src/lease_rag/dev/data.py`, `SEARCH_PHRASES`) gives three processed, city-assigned
synthetic contracts one known phrase each, in a second chunk on page 2 that does not carry the
contract number. Every word of a phrase occurs in no other seeded chunk, so a search for the
phrase has exactly one expected contract:

| Contract | City | Phrase |
|---|---|---|
| SYN-0002 | Riyadh (user A) | صيانة المصاعد الكهربائية على المؤجر طوال مدة الإيجار |
| SYN-0004 | Jeddah (user A) | تسليم مفاتيح المستودع الشمالي قبل نهاية الشهر |
| SYN-0006 | Dammam (user B) | تأمين المبنى ضد الحريق يدفعه المستأجر سنويا |

Scenario 6 expects user A to find SYN-0002 first for part of its phrase, and never to see
SYN-0006 for part of its phrase. The stack embeds the seeded chunks after the API is up
(`docker compose --env-file .env.dev --profile api run --rm backfill-embeddings`), so the
search is hybrid as in the application; without that step it still finds the phrases by keyword.

The Vite dev server uses the real search client too. To work on the search screen without the
backend endpoint, start it with the mock: `VITE_SEARCH_MOCK=1 npm run dev`. The production build
never contains the mock (`npm run check:bundle`).

## Chat

Scenarios 8 and 17 check the real `POST /api/chat`. The compose `api` has no chat model unless
`LEASE_LLM_PROVIDER` is set (then the chat answers 503 and both scenarios check only the neutral
message, then skip). For a streamed, cited answer, start the API with the deterministic fake:

```sh
LEASE_LLM_PROVIDER=fake docker compose --env-file .env.dev --profile api up --detach --wait api
```

The settings refuse `fake` outside `LEASE_ENVIRONMENT` development or test. CI runs the fake and
sets `E2E_CHAT_MODEL=fake`, so there a 503 fails both scenarios instead of skipping (F-126).

## Limits

- One worker, no retries. At most **one** failed login in the whole suite (the login rate limit is
  5 failures per 15 minutes per source).
- Every test fails if the page requests anything outside `localhost` / `127.0.0.1`.
- Traces and screenshots are kept only for failing tests, in `test-results/`, which is git-ignored.
  Do not attach them to issues or pull requests.

## Agentic chat results (P-19)

`e2e/agentic.spec.ts` runs only with `E2E_CHAT_MODEL=fake_tools`, against an API started with
`LEASE_LLM_PROVIDER=fake_tools` (development and test only). The fake model calls a fixed tool
for three questions (`E2E_TOOL_QUESTIONS` in `src/lease_rag/providers/fake.py`):
«اعرض كل عقودي» (list), «كم عدد عقودي؟» (count), «ما متوسط الإيجار السنوي لعقودي؟»
(aggregate). The tools run for real on the synthetic seed; the scenarios check the `results`
events for `E2E_USER_A`; `e2e/agentic-ui.spec.ts` (same conditions) checks how the chat screen
shows them. CI runs both in the fake_tools step.

## Stubbed scenarios (no backend)

`e2e/terms-axe.spec.ts`, `e2e/p23-stubbed.spec.ts` and `e2e/p23-decisions-stubbed.spec.ts` answer
every `/api` request themselves (`page.route`) with the shapes documented in
`docs/design/frontend-api-needs.md`. They need only the Vite dev server and no user variable:

```sh
npx playwright test e2e/terms-axe.spec.ts e2e/p23-stubbed.spec.ts e2e/p23-decisions-stubbed.spec.ts
```

`p23-stubbed.spec.ts` covers the P-23 screens (the full contracts table, the upload screen, the
upload grant, the search on the reader list): axe and keyboard-only use. It proves nothing about
the real API; the end-to-end scenarios for those screens follow when the backend routes exist.

`p23-decisions-stubbed.spec.ts` covers the administrator's decision on uploads
(`/admin/uploads`): a version beside the confirmed values, accept, a `409`, reject with its
confirmation step, and a renewal that goes to the prefilled confirmation — axe and
keyboard-only use. Its end-to-end scenarios wait for the backend's routes on `main`.

## P-23 (e2e/p23.spec.ts)

Scenarios 19 to 24 run against the real API (migration 0036): the full contracts table, the `q`
search on the reader list, the upload grant and the target picker. Scenario 22 gives user A the
right to upload through the users screen and takes it away again (also in `finally`), so run it
on a disposable stack. While `GET /api/uploads` does not exist (backend part 2) the scenario
stubs that one answer; everything else is the real API.

The suite asks more of the API as the seed administrator than the general limit allows (120
requests per user in 60 seconds): on a fast machine a scenario then gets a `429`. Start the `api`
of a test stack with a higher limit, as the e2e job of CI does (`compose.yaml` passes the
variable; its default stays 120):

```sh
LEASE_RATE_LIMIT_API_PER_MINUTE=1000 LEASE_LLM_PROVIDER=fake \
  docker compose --env-file .env.dev --profile api up --detach --wait api
```

Without it, a `429` in the request log of a failing scenario means this limit, not a defect of the
scenario. What the contracts tables show on a `429`, and that they recover, is checked in Vitest
(`AdminContracts.test.tsx`, `App.test.tsx`), not here. A failing scenario of this spec prints what
the page asked the API and how each request ended (paths, statuses, parameter names only).
