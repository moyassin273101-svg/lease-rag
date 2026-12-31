#!/bin/sh
# Runs inside the database container, as the superuser over the local socket: every table is
# under forced row-level security, so no other role sees all rows. Called by deploy/bin only.
#   dump            the database (pg_dump, custom format) on standard output; the row counts of
#                   the SAME snapshot go to /tmp/counts.json (memory)
#   counts          prints the numbers of the last dump
#   check           prints the numbers of the database as it is now
#   roles           the roles, without their passwords
#   migrations      the applied migration numbers
#   people          how many contracts and people the database holds
#   restore         reads a dump on standard input into a new database that takes the old one's
#                   place, then ANALYZE (F-142)
#   hashes          "<sha256>  <sha256>.pdf" of every registered document, each once (a rejected
#                   file can be registered a second time)
#   synthetic-user  a person for the restore test; the password's hash on standard input
#   set-password R  sets a role's password; two lines on standard input (see rotate.sh)
set -eu
export PGUSER=postgres PGHOST=/var/run/postgresql
# No value of a failing statement in the server's log.
export PGOPTIONS="-c log_min_error_statement=panic -c log_min_duration_statement=-1"
[ "${1:-}" = set-password ] || { PGPASSWORD="$(cat /run/secrets/LEASE_DB_SUPERUSER_PASSWORD)"; export PGPASSWORD; }
db="${LEASE_DB_NAME:?}"
query() { psql --no-psqlrc -v ON_ERROR_STOP=1 -qAt "$@"; }

# One JSON object: rows per table, tables under forced row-level security, policies, migrations.
cat > /tmp/counts.sql <<'SQL'
SELECT jsonb_build_object(
  'tables', (SELECT jsonb_object_agg(format('%s.%s', n.nspname, c.relname),
       (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text::bigint)
     FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE c.relkind IN ('r', 'p') AND n.nspname IN ('app', 'authz', 'maint', 'migrate')),
  'without_forced_rls', (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE c.relkind IN ('r', 'p') AND n.nspname IN ('app', 'authz', 'maint', 'migrate', 'ext', 'public')
       AND NOT (c.relrowsecurity AND c.relforcerowsecurity)),
  'policies', (SELECT count(*) FROM pg_policy),
  'functions', (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname IN ('app', 'authz', 'maint', 'ingest', 'migrate')),
  'migrations', (SELECT jsonb_agg(version ORDER BY version) FROM migrate.schema_migrations))
SQL

case "${1:-}" in
  dump)
    exec 3>&1
    # The session keeps its snapshot open while pg_dump, which uses it, runs.
    psql --no-psqlrc -v ON_ERROR_STOP=1 -qAt -d "$db" -o /dev/null <<SQL
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot() AS id \gset
\setenv SNAPSHOT :id
\o /tmp/counts.json
\i /tmp/counts.sql
\o /dev/null
\! pg_dump --format=custom --compress=gzip:6 --create --snapshot="\$SNAPSHOT" --dbname="$db" >&3 3>&-
\if :SHELL_ERROR
  \warn pg_dump failed
  SELECT 1 / 0;
\endif
COMMIT;
SQL
    ;;
  counts) cat /tmp/counts.json ;;
  check) query -d "$db" -f /tmp/counts.sql ;;
  roles) pg_dumpall --roles-only --no-role-passwords ;;
  migrations)
    if [ "$(query -d "$db" -c "SELECT to_regclass('migrate.schema_migrations') IS NOT NULL")" = t ]; then
      query -d "$db" -c "SELECT version FROM migrate.schema_migrations ORDER BY version"
    fi ;;
  people)
    if [ "$(query -d "$db" -c "SELECT to_regclass('app.contracts') IS NOT NULL")" = t ]; then
      query -d "$db" -F ' ' -c "SELECT (SELECT count(*) FROM app.contracts), (SELECT count(*) FROM app.users WHERE NOT is_service)"
    else
      echo "0 0"
    fi ;;
  hashes)
    query -d "$db" -c "SELECT DISTINCT encode(content_sha256, 'hex') || '  ' || encode(content_sha256, 'hex') || '.pdf' FROM app.contract_documents ORDER BY 1" ;;
  restore)
    query -d postgres -c "DROP DATABASE IF EXISTS \"$db\" WITH (FORCE)"
    pg_restore --create --exit-on-error --dbname=postgres
    query -d "$db" -c "ANALYZE" ;;
  synthetic-user)
    # The restore test only: refused in a database container that has a network.
    [ "$(ls /sys/class/net)" = lo ] || { echo "only for the restore test" >&2; exit 2; }
    IFS= read -r hash
    query -d "$db" -v hash="$hash" <<'SQL'
WITH person AS (
  INSERT INTO app.users (external_subject, email, display_name)
  VALUES ('restore-test:synthetic', 'restore-test@synthetic.invalid', 'Restore test (synthetic)')
  RETURNING id)
INSERT INTO app.user_credentials (user_id, login_name, password_hash, must_change)
SELECT id, 'restore-test', :'hash', false FROM person;
SQL
    ;;
  set-password)
    case "${2:-}" in postgres | lease_[a-z]*) ;; *) echo "unknown role" >&2; exit 2 ;; esac
    IFS= read -r PGPASSWORD; export PGPASSWORD
    IFS= read -r new
    query -d postgres <<SQL
SET log_statement = 'none';
SET password_encryption = 'scram-sha-256';
ALTER ROLE "$2" PASSWORD '$new';
SQL
    ;;
  *) echo "usage: dump.sh dump|counts|check|roles|migrations|people|restore|hashes|set-password" >&2; exit 2 ;;
esac
