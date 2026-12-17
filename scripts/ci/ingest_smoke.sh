#!/bin/sh
# Ingestion smoke run (CI; also usable locally): the containers of compose.yaml as they are.
#
#   sh scripts/ci/ingest_smoke.sh        # needs .env.dev, a migrated and seeded database, and
#                                        # the image lease-rag-ingest:local
#
# Registers two synthetic contracts (one text-layer, one scanned) and a changed copy of the first
# as lease_fetch, starts the three Stage A sandboxes and the loader, waits until the jobs
# succeeded, counts what was loaded for the two submitted document versions, and then checks on the
# RUNNING sandboxes what T16 asks for: no network, no credential, a read-only root file system.
# Reads state as the database superuser inside the db container (inspection only, as the
# pg_hba check of the workflow does). Prints counts and status codes, never contract text.
set -eu

compose() { docker compose --env-file .env.dev "$@"; }

sql() {
  # One statement on stdin; unaligned, tuples only.
  # shellcheck disable=SC2016  # expanded by the shell inside the container
  compose exec -T db sh -c \
    'PGPASSWORD="$POSTGRES_PASSWORD" psql -U postgres -d "$LEASE_DB_NAME" -At -v ON_ERROR_STOP=1'
}

fail() {
  echo "::error::$1"
  compose --profile ingest logs --no-color --tail 40 stage-a0 stage-a1 stage-a2 loader || true
  exit 1
}

SANDBOXES="stage-a0 stage-a1 stage-a2"

# The synthetic PDFs are generated, not committed (.gitignore refuses every PDF); the test suite
# writes them, or: LEASE_ENVIRONMENT=development PYTHONPATH=src python -m lease_rag.dev.synthetic \
#   --out tests/fixtures/synthetic --count 4 --seed 7 --scanned-every 3
for name in syn-001-text syn-003-scanned; do
  [ -f "tests/fixtures/synthetic/${name}.pdf" ] || fail "tests/fixtures/synthetic/${name}.pdf is missing: generate the synthetic set first"
done

# The checks count the rows of the document versions submitted in THIS run, found by the hash of
# the submitted bytes (unique per document version), never by file name: the same name can hold
# older versions that were loaded by an earlier run.
document_id() {
  # $1: a PDF file. Prints the ID of the document version with these bytes, or nothing.
  digest="$(sha256sum "$1" | cut -c1-64)"
  case "${digest}" in *[!0-9a-f]* | "") fail "no SHA-256 for $1" ;; esac
  echo "SELECT id FROM app.contract_documents WHERE content_sha256 = decode('${digest}', 'hex')" | sql
}

# Each file is registered under an item ID stated here; the tool takes none from a file name.
registered="$(compose run --rm register \
  --item smoke:text /input/syn-001-text.pdf --item smoke:scanned /input/syn-003-scanned.pdf)"
echo "${registered}"
if echo "${registered}" | grep -Ev ': (new_contract|duplicate)$' | grep -q .; then
  fail "a smoke file was not registered"
fi

# A changed file as the next version of the first item, named with the eTag of the version it
# replaces (development: the first 32 hex digits of that file's SHA-256). It is loaded too, the
# checks below must not count it, and it ends as the item's current version.
TEXT_ETAG="$(sha256sum tests/fixtures/synthetic/syn-001-text.pdf | cut -c1-32)"
CHANGED_DIR="tests/fixtures/synthetic/.smoke-changed"
rm -rf "${CHANGED_DIR}"
mkdir -p "${CHANGED_DIR}"
trap 'rm -rf "${CHANGED_DIR}"' EXIT
{
  cat tests/fixtures/synthetic/syn-001-text.pdf
  printf '\n%%%% changed copy of the smoke run\n'
} > "${CHANGED_DIR}/syn-001-text.pdf"
changed="$(LEASE_REGISTER_INPUT="./${CHANGED_DIR}" compose run --rm register \
  --item smoke:text --replaces-etag "${TEXT_ETAG}" /input/syn-001-text.pdf)"
echo "changed copy, ${changed}"
if echo "${changed}" | grep -Ev ': (new_version|duplicate)$' | grep -q .; then
  fail "the changed copy was not registered as a version of the same source item"
fi

TEXT_ID="$(document_id tests/fixtures/synthetic/syn-001-text.pdf)"
SCANNED_ID="$(document_id tests/fixtures/synthetic/syn-003-scanned.pdf)"
CHANGED_ID="$(document_id "${CHANGED_DIR}/syn-001-text.pdf")"
for id in "${TEXT_ID}" "${SCANNED_ID}" "${CHANGED_ID}"; do
  case "${id}" in *[!0-9a-f-]* | "") fail "a submitted document version was not found" ;; esac
done
[ "${CHANGED_ID}" != "${TEXT_ID}" ] || fail "the changed copy is not a document version of its own"
SUBMITTED="'${TEXT_ID}', '${SCANNED_ID}'"

# shellcheck disable=SC2086  # the list is meant to be split
compose --profile ingest up --detach $SANDBOXES loader

# Documents with a succeeded job, and jobs that ended otherwise, of the given document versions.
jobs() {
  echo "SELECT count(DISTINCT j.document_id) FILTER (WHERE j.status = 'succeeded') || ' ' ||
               count(*) FILTER (WHERE j.status NOT IN ('queued', 'running', 'succeeded'))
        FROM app.ingestion_jobs j WHERE j.document_id IN ($1)" | sql
}

attempt=0
while :; do
  state="$(jobs "${SUBMITTED}, '${CHANGED_ID}'")"
  succeeded="${state% *}"
  broken="${state#* }"
  echo "documents loaded: ${succeeded}/3, jobs ended otherwise: ${broken}"
  [ "${broken}" = "0" ] || fail "an ingestion job did not succeed"
  [ "${succeeded}" = "3" ] && break
  attempt=$((attempt + 1))
  [ "${attempt}" -lt 100 ] || fail "the ingestion jobs did not finish in time"
  sleep 3
done
[ "$(jobs "${SUBMITTED}")" = "2 0" ] || fail "expected both submitted documents loaded"

loaded="$(echo "SELECT (SELECT count(*) FROM app.contract_pages WHERE document_id IN (${SUBMITTED})) || ' ' ||
                       (SELECT count(DISTINCT text_source) FROM app.contract_pages
                         WHERE document_id IN (${SUBMITTED})) || ' ' ||
                       (SELECT count(*) FROM app.contract_chunks WHERE document_id IN (${SUBMITTED})) || ' ' ||
                       (SELECT count(*) FROM app.contract_fields
                         WHERE document_id IN (${SUBMITTED}) AND verified)" | sql)"
echo "pages, text sources, chunks, verified fields: ${loaded}"
# shellcheck disable=SC2086  # four numbers, split on purpose
set -- $loaded
[ "$1" = "6" ] || fail "expected 6 pages"
[ "$2" = "2" ] || fail "expected a text-layer and an OCR contract"
[ "$3" -ge 8 ] || fail "expected chunks for both contracts"
[ "$4" = "0" ] || fail "a machine-read field is marked verified"

# The count by ID leaves the other version out: the same source items hold more pages than the
# 6 counted above (the changed copy is loaded), so a count by item would have been wrong.
by_item="$(echo "SELECT count(*) FROM app.contract_pages p JOIN app.contract_documents d
                   ON d.id = p.document_id
                 WHERE d.source_item_id IN ('smoke:text', 'smoke:scanned')" | sql)"
echo "pages of every version of the two items: ${by_item}"
[ "${by_item}" -gt 6 ] || fail "the changed copy was not loaded as a version of its own"

# Current versions: the changed copy replaced the first file; the scanned file is its item's
# only version. Each current version has a current run.
current="$(echo "SELECT string_agg(CASE WHEN is_current AND current_run_id IS NOT NULL
                                        THEN 'current' ELSE 'previous' END, ' ' ORDER BY ord)
                 FROM unnest(ARRAY['${TEXT_ID}', '${SCANNED_ID}', '${CHANGED_ID}']::uuid[])
                        WITH ORDINALITY AS wanted(id, ord)
                 JOIN app.contract_documents d USING (id)" | sql)"
echo "first file, scanned file, changed copy: ${current}"
[ "${current}" = "previous current current" ] || fail "the current versions are not as expected"

for service in $SANDBOXES; do
  container="$(compose --profile ingest ps --quiet "${service}")"
  [ -n "${container}" ] || fail "${service} is not running"
  facts="$(docker inspect --format \
    '{{.HostConfig.NetworkMode}} {{.HostConfig.ReadonlyRootfs}} {{.Config.User}}' "${container}")"
  echo "${service}: ${facts}"
  [ "${facts}" = "none true 10001:10001" ] || fail "${service} is not isolated as declared"
  if docker exec "${container}" env | grep -Eq '^LEASE_(DB|AUTH)_|PASSWORD|SECRET|TOKEN'; then
    fail "${service} holds a credential variable"
  fi
  if docker exec "${container}" python -c \
    "import socket; socket.create_connection(('db', 5432), timeout=3)" 2>/dev/null; then
    fail "${service} reached the database host"
  fi
  if docker exec "${container}" sh -c ': > /app/probe' 2>/dev/null; then
    fail "${service} wrote to its root file system"
  fi
done

loader="$(compose --profile ingest ps --quiet loader)"
# The loader commits "succeeded" and then removes its scratch directory: give it a moment.
attempt=0
while :; do
  left="$(docker exec "${loader}" sh -c 'ls -A /scratch | wc -l')"
  [ "${left}" = "0" ] && break
  attempt=$((attempt + 1))
  [ "${attempt}" -lt 15 ] || fail "the scratch directory still holds ${left} job directories"
  sleep 1
done
if docker exec "${loader}" sh -c ': > /store/probe' 2>/dev/null; then
  fail "the loader wrote to the store"
fi

# shellcheck disable=SC2086
compose --profile ingest stop $SANDBOXES loader
echo "ingestion smoke run: OK"
