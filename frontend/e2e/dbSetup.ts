// Test state the API cannot create: a contract waiting for its city and number. Used only when a
// stack has none left (the seed has one, SYN-0009; a rerun on the same stack has used it), and
// only with E2E_DB_SETUP=1. It runs one statement in the development db container, as the
// ingestion smoke script does (scripts/ci/ingest_smoke.sh): psql inside the container, the
// password from the container's own environment, nothing in a file or on the command line.
// Synthetic values only; the row is deleted again after the test (derived rows cascade; the audit
// log keeps no foreign key to contracts).
import { execFileSync } from 'node:child_process'

// Playwright runs from frontend/; compose runs from the repository root.
const REPO = '..'
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const SAFE_NUMBER = /^DOC-E2E-[A-Z0-9]{1,40}$/

export function dbSetupAllowed(): boolean {
  return process.env['E2E_DB_SETUP'] === '1'
}

function sql(statement: string): void {
  // Extra compose arguments for a non-default project (for example "-p lease-rag-e2e -f ...").
  const extra = (process.env['E2E_COMPOSE_ARGS'] ?? '').split(' ').filter((part) => part !== '')
  execFileSync(
    'docker',
    [
      'compose',
      '--env-file',
      process.env['E2E_ENV_FILE'] ?? '.env.dev',
      ...extra,
      'exec',
      '-T',
      'db',
      'sh',
      '-c',
      'PGPASSWORD="$POSTGRES_PASSWORD" psql -U postgres -d "$LEASE_DB_NAME" -At -v ON_ERROR_STOP=1',
    ],
    { cwd: REPO, input: statement, stdio: ['pipe', 'ignore', 'pipe'] },
  )
}

/** Inserts a synthetic contract in the reserved UNASSIGNED city; returns its ID. */
export function createWaitingContract(number: string): string {
  if (!SAFE_NUMBER.test(number)) {
    throw new Error('unexpected synthetic number')
  }
  const id = crypto.randomUUID()
  // Both values are checked above: a UUID made here and a fixed-shape synthetic number.
  sql(`INSERT INTO app.contracts (id, contract_number) VALUES ('${id}', '${number}');`)
  return id
}

export function deleteContract(id: string): void {
  if (!UUID.test(id)) {
    throw new Error('unexpected contract ID')
  }
  sql(`DELETE FROM app.contracts WHERE id = '${id}';`)
}
