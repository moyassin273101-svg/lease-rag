#!/bin/sh
# Marks the database of ONE compose project as a test database, so the database tests may run
# against it (tests/db/conftest.py). The tests delete sessions, grants and other rows after
# every test: never mark a demo database, and give a demo its own compose project.
#
#   sh scripts/dev/mark-test-db.sh <compose-project>      e.g. lease-rag (CI), lease-rag-test
#
# The marker is a database-level setting (ALTER DATABASE ... SET lease.test_database = on). Only
# the PostgreSQL superuser sets it, here, by this explicit command; the application roles cannot.
set -eu

project="${1:-}"
if [ -z "$project" ]; then
  echo "usage: sh scripts/dev/mark-test-db.sh <compose-project>" >&2
  exit 2
fi

# shellcheck disable=SC2016  # expanded by the shell inside the container
# psql substitutes :"db" (quoted as an identifier) only in its input, not in -c.
docker compose -p "$project" --env-file .env.dev exec -T db sh -c \
  'printf "%s\n" "ALTER DATABASE :\"db\" SET lease.test_database = '"'"'on'"'"';" |
     PGPASSWORD="$POSTGRES_PASSWORD" psql -U postgres -d postgres -v ON_ERROR_STOP=1 -q -v db="$LEASE_DB_NAME"'
echo "marked the database of compose project '$project' as a test database"
