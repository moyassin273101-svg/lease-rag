// Test state the API cannot create: a contract waiting for its city and number. Used only when a
// stack has none left (the seed has one, SYN-0009; a rerun on the same stack has used it).
//
// Guards (it can never touch the development database):
// - it refuses unless E2E_DB_SETUP=1 AND E2E_COMPOSE_ARGS names the e2e compose project
//   (`-p lease-rag-e2e`); every docker call carries that project, never the default one;
// - it deletes only rows it created in this process, by ID and synthetic number together.
//
// It runs one statement in that project's db container, as scripts/ci/ingest_smoke.sh does: psql
// inside the container, the password from the container's own environment, nothing in a file or
// on the command line. Synthetic values only; derived rows cascade, the audit log keeps no
// foreign key to contracts.
import { execFileSync } from 'node:child_process'

// Playwright runs from frontend/; compose runs from the repository root.
const REPO = '..'
export const E2E_PROJECT = 'lease-rag-e2e'
const SAFE_NUMBER = /^DOC-E2E-[A-Z0-9]{1,40}$/

/** The contracts this process created: the only rows it may delete. */
const created = new Map<string, string>()

function composeArgs(): string[] {
  return (process.env['E2E_COMPOSE_ARGS'] ?? '').split(' ').filter((part) => part !== '')
}

/** The one compose project named by E2E_COMPOSE_ARGS (`-p NAME` or `--project-name NAME`). */
function projectOf(args: readonly string[]): string | null {
  const names = args.flatMap((arg, i) => (arg === '-p' || arg === '--project-name' ? [args[i + 1] ?? ''] : []))
  return names.length === 1 ? (names[0] ?? null) : null
}

export function dbSetupAllowed(): boolean {
  return process.env['E2E_DB_SETUP'] === '1' && projectOf(composeArgs()) === E2E_PROJECT
}

function sql(statement: string): void {
  const args = composeArgs()
  if (!dbSetupAllowed()) {
    throw new Error(`database setup refused: needs E2E_DB_SETUP=1 and -p ${E2E_PROJECT}`)
  }
  execFileSync(
    'docker',
    [
      'compose',
      '--env-file',
      process.env['E2E_ENV_FILE'] ?? '.env.dev',
      ...args,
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
  // Both values are checked: a UUID made here and a fixed-shape synthetic number.
  sql(`INSERT INTO app.contracts (id, contract_number) VALUES ('${id}', '${number}');`)
  created.set(id, number)
  return id
}

/** Deletes a contract this process created; any other ID is refused. */
export function deleteContract(id: string): void {
  const number = created.get(id)
  if (number === undefined) {
    throw new Error('refused: not a contract this test created')
  }
  sql(`DELETE FROM app.contracts WHERE id = '${id}' AND contract_number = '${number}';`)
  created.delete(id)
}
