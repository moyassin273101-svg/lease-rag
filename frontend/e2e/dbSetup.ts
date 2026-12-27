// Test state the API cannot create: a contract waiting for its city and number. Used only when a
// stack has none left (the seed has one, SYN-0009; a rerun on the same stack has used it).
//
// Guards (it can never touch the development database):
// - it refuses unless E2E_DB_SETUP=1 AND E2E_COMPOSE_ARGS names the e2e compose project
//   (`-p lease-rag-e2e`); every docker call carries that project, never the default one;
// - it deletes only rows it created in this process, by ID and synthetic number together (the
//   provisional DOC-E2E-… number, or the SYN-E2E-… number a test confirmed it under).
//
// Since page images (F-141, migration 0035) a waiting contract can be confirmed only when its
// current document has a picture of every page: the contract gets a one-page current document
// (a finished job and run and one searchable chunk, as the seed makes them; the database lets
// no document be current without them) and a 1 × 1 gray PNG as that page.
//
// It runs one transaction in that project's db container, as scripts/ci/ingest_smoke.sh does: psql
// inside the container, the password from the container's own environment, nothing in a file or
// on the command line. Synthetic values only; the derived rows are deleted with the contract, the
// audit log keeps no foreign key to contracts.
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

// A valid 1 × 1 8-bit grayscale PNG, light gray: says nothing, as the seed's placeholder.
const PAGE_PNG =
  '89504e470d0a1a0a0000000d49484452000000010000000108000000003a7e9b550000000a4944415478da63780d0000ed00ec718d16d30000000049454e44ae426082'
const PAGE_BYTES = PAGE_PNG.length / 2

/**
 * Inserts a synthetic contract in the reserved UNASSIGNED city, with a current one-page
 * document and the picture of that page; returns its ID.
 */
export function createWaitingContract(number: string): string {
  if (!SAFE_NUMBER.test(number)) {
    throw new Error('unexpected synthetic number')
  }
  const id = crypto.randomUUID()
  const doc = crypto.randomUUID()
  const job = crypto.randomUUID()
  const run = crypto.randomUUID()
  // Every value is checked or made here: UUIDs, a fixed-shape synthetic number, constants.
  const derived = `SELECT c.id, c.city_id, c.archived FROM app.contracts c WHERE c.id = '${id}'`
  sql(`BEGIN;
INSERT INTO app.contracts (id, contract_number) VALUES ('${id}', '${number}');
INSERT INTO app.contract_documents (id, contract_id, city_id, archived, version, source_item_id,
  source_etag, source_path, source_modified_at, source_modified_by, content_sha256, page_count)
  SELECT '${doc}', c.id, c.city_id, c.archived, 1, 'e2e-item-${number}', 'e2e-etag-1',
    '/e2e/synthetic/${number}.pdf', now(), 'uploader@e2e.invalid', sha256('${number}'::bytea), 1
  FROM (${derived}) c;
INSERT INTO app.contract_pages (id, contract_id, city_id, archived, document_id, page_number, text_source)
  SELECT gen_random_uuid(), c.id, c.city_id, c.archived, '${doc}', 1, 'text_layer_repaired' FROM (${derived}) c;
INSERT INTO app.page_images (contract_id, city_id, archived, document_id, page_number, sha256,
  byte_size, width, height, image)
  SELECT c.id, c.city_id, c.archived, '${doc}', 1, sha256('\\x${PAGE_PNG}'::bytea), ${String(PAGE_BYTES)}, 1, 1,
    '\\x${PAGE_PNG}'::bytea FROM (${derived}) c;
INSERT INTO app.ingestion_jobs (id, contract_id, city_id, archived, document_id, content_sha256, kind,
  status, attempts, submitted_by)
  SELECT '${job}', c.id, c.city_id, c.archived, '${doc}', sha256('${number}'::bytea), 'sync', 'succeeded', 1,
    (SELECT u.id FROM app.users u ORDER BY u.id LIMIT 1) FROM (${derived}) c;
INSERT INTO app.extraction_runs (id, contract_id, city_id, archived, job_id, document_id, stage, status,
  started_at, finished_at)
  SELECT '${run}', c.id, c.city_id, c.archived, '${job}', '${doc}', 'stage_a', 'succeeded', now(), now()
  FROM (${derived}) c;
INSERT INTO app.contract_chunks (id, contract_id, city_id, archived, document_id, extraction_run_id,
  chunk_index, text, page_from, page_to, char_start, char_end, search_text)
  SELECT gen_random_uuid(), c.id, c.city_id, c.archived, '${doc}', '${run}', 0, 'Synthetic e2e page.', 1, 1, 0, 19,
    'synthetic e2e page' FROM (${derived}) c;
UPDATE app.contract_documents SET current_run_id = '${run}', is_current = true WHERE id = '${doc}';
COMMIT;`)
  created.set(id, number)
  return id
}

/** The numbers a created contract may carry: its own, or the same run confirmed as SYN-E2E-…. */
function numbersOf(number: string): string {
  return `'${number}', '${number.replace(/^DOC-/, 'SYN-')}'`
}

/** Deletes a contract this process created, with the rows made for it; any other ID is refused. */
export function deleteContract(id: string): void {
  const number = created.get(id)
  if (number === undefined) {
    throw new Error('refused: not a contract this test created')
  }
  const own = `c.id = '${id}' AND c.contract_number IN (${numbersOf(number)})`
  const mine = `contract_id = '${id}' AND EXISTS (SELECT 1 FROM app.contracts c WHERE ${own})`
  // A current document and its run refer to each other (both ON DELETE RESTRICT) and no
  // migration removes a current version, so the deletes run with triggers and foreign keys off,
  // for this transaction only (SET LOCAL; this disposable stack only, see the guards above).
  // The check at the end restores the guarantee: no column with a foreign key to contracts(id)
  // (contract_id in the derived tables, renews_contract_id in contracts itself) may keep the ID
  // of this contract, or the whole transaction is rolled back.
  sql(`BEGIN;
SET LOCAL session_replication_role = replica;
DELETE FROM app.page_images WHERE ${mine};
DELETE FROM app.contract_pages WHERE ${mine};
DELETE FROM app.contract_chunks WHERE ${mine};
DELETE FROM app.extraction_runs WHERE ${mine};
DELETE FROM app.ingestion_jobs WHERE ${mine};
DELETE FROM app.contract_documents WHERE ${mine};
DELETE FROM app.contracts c WHERE ${own};
DO $$
DECLARE
  t regclass;
  col name;
  n bigint;
BEGIN
  IF EXISTS (SELECT 1 FROM app.contracts WHERE id = '${id}') THEN
    RAISE EXCEPTION 'the test contract was not deleted';
  END IF;
  -- Every column of every foreign key that points at app.contracts(id), whatever its name:
  -- contract_id, and also the self-reference app.contracts.renews_contract_id.
  FOR t, col IN SELECT DISTINCT k.conrelid::regclass, a.attname FROM pg_constraint k
           CROSS JOIN LATERAL unnest(k.conkey, k.confkey) AS u(col, ref)
           JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.col
           JOIN pg_attribute r ON r.attrelid = k.confrelid AND r.attnum = u.ref AND r.attname = 'id'
           WHERE k.contype = 'f' AND k.confrelid = 'app.contracts'::regclass LOOP
    EXECUTE format('SELECT count(*) FROM %s WHERE %I = $1', t, col) INTO n USING '${id}'::uuid;
    IF n > 0 THEN
      RAISE EXCEPTION 'rows of the test contract left in % (%)', t, col;
    END IF;
  END LOOP;
END $$;
COMMIT;`)
  created.delete(id)
}
