#!/bin/sh
# Ingestion smoke run (CI; also usable locally): the containers of compose.yaml as they are.
#
#   sh scripts/ci/ingest_smoke.sh        # needs .env.dev, a migrated and seeded database, and
#                                        # the image lease-rag-ingest:local
#
# Registers two synthetic contracts (one text-layer, one scanned) as lease_fetch, starts the three
# Stage A sandboxes and the loader, waits until both jobs succeeded, and then checks on the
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

# The checks below count the documents of these two source items. They are right only if each
# item has ONE version: a "new_version" answer means the database holds other content under
# these names from an earlier run, and the counts would mix the two.
registered="$(compose run --rm register /input/syn-001-text.pdf /input/syn-003-scanned.pdf)"
echo "${registered}"
if echo "${registered}" | grep -Ev ': (new_contract|duplicate)$' | grep -q .; then
  fail "the smoke files are registered with other content already: recreate the development database"
fi
# shellcheck disable=SC2086  # the list is meant to be split
compose --profile ingest up --detach $SANDBOXES loader

JOBS="SELECT count(*) FILTER (WHERE j.status = 'succeeded') || ' ' ||
             count(*) FILTER (WHERE j.status NOT IN ('queued', 'running', 'succeeded'))
      FROM app.ingestion_jobs j JOIN app.contract_documents d ON d.id = j.document_id
      WHERE d.source_item_id IN ('dev:syn-001-text', 'dev:syn-003-scanned')"

attempt=0
while :; do
  state="$(echo "$JOBS" | sql)"
  succeeded="${state% *}"
  broken="${state#* }"
  echo "jobs succeeded: ${succeeded}/2, ended otherwise: ${broken}"
  [ "${broken}" = "0" ] || fail "an ingestion job did not succeed"
  [ "${succeeded}" = "2" ] && break
  attempt=$((attempt + 1))
  [ "${attempt}" -lt 100 ] || fail "the ingestion jobs did not finish in time"
  sleep 3
done

LOADED="SELECT (SELECT count(*) FROM app.contract_pages p JOIN app.contract_documents d
                 ON d.id = p.document_id WHERE d.source_item_id IN ('dev:syn-001-text', 'dev:syn-003-scanned')) || ' ' ||
               (SELECT count(DISTINCT p.text_source) FROM app.contract_pages p
                 JOIN app.contract_documents d ON d.id = p.document_id
                 WHERE d.source_item_id IN ('dev:syn-001-text', 'dev:syn-003-scanned')) || ' ' ||
               (SELECT count(*) FROM app.contract_chunks c JOIN app.contract_documents d
                 ON d.id = c.document_id WHERE d.source_item_id IN ('dev:syn-001-text', 'dev:syn-003-scanned')) || ' ' ||
               (SELECT count(*) FROM app.contract_fields f JOIN app.contract_documents d
                 ON d.id = f.document_id WHERE d.source_item_id IN ('dev:syn-001-text', 'dev:syn-003-scanned') AND f.verified)"
loaded="$(echo "$LOADED" | sql)"
echo "pages, text sources, chunks, verified fields: ${loaded}"
# shellcheck disable=SC2086  # four numbers, split on purpose
set -- $loaded
[ "$1" = "6" ] || fail "expected 6 pages"
[ "$2" = "2" ] || fail "expected a text-layer and an OCR contract"
[ "$3" -ge 8 ] || fail "expected chunks for both contracts"
[ "$4" = "0" ] || fail "a machine-read field is marked verified"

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
