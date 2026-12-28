#!/bin/sh
# Adds the roles of the upload mover (P-23: lease_mover_x, lease_mover) to the database of ONE
# compose project that was created before them, so that migration 0037 can run without the
# database being recreated. A new database gets them from docker/postgres/initdb/10-bootstrap.sh;
# this script makes the same roles with the same settings and changes nothing else. It can be
# run again: an existing role keeps its attributes and gets the password of .env.dev.
#
#   sh scripts/dev/init-env.sh                             # adds LEASE_DB_MOVER_PASSWORD
#   docker compose --env-file .env.dev up -d db            # the container gets the new variable
#   sh scripts/dev/add-mover-role.sh <compose-project>     # e.g. lease-rag
#
# Only the PostgreSQL superuser creates roles, here, by this explicit command. The password is
# read inside the container from its environment and is never printed; statement logging is
# switched off for the session, so the server's log does not get it either.
set -eu

project="${1:-}"
if [ -z "$project" ]; then
  echo "usage: sh scripts/dev/add-mover-role.sh <compose-project>" >&2
  exit 2
fi

# shellcheck disable=SC2016  # expanded by the shell inside the container
docker compose -p "$project" --env-file .env.dev exec -T db sh -c '
: "${LEASE_DB_MOVER_PASSWORD:?start the db service again after scripts/dev/init-env}"
PGPASSWORD="$POSTGRES_PASSWORD" psql -U postgres -d postgres -v ON_ERROR_STOP=1 -q \
  -v db="$LEASE_DB_NAME" -v mover_pw="$LEASE_DB_MOVER_PASSWORD" <<"SQL"
-- As docker/postgres/initdb/10-bootstrap.sh: the server logs DDL (compose.yaml), and the
-- statement that sets the password must not reach its log.
SET log_statement = $$none$$;
SET log_min_error_statement = $$panic$$;
SET log_min_duration_statement = -1;
SELECT NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = $$lease_mover_x$$) AS no_group,
       NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = $$lease_mover$$) AS no_login \gset
\if :no_group
CREATE ROLE lease_mover_x NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
\endif
\if :no_login
CREATE ROLE lease_mover LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
\endif
ALTER ROLE lease_mover PASSWORD :'"'"'mover_pw'"'"';
GRANT lease_mover_x TO lease_mover WITH INHERIT TRUE, SET FALSE;
ALTER ROLE lease_mover SET search_path = pg_catalog;
ALTER ROLE lease_mover SET statement_timeout = $$30s$$;
ALTER ROLE lease_mover SET lock_timeout = $$5s$$;
ALTER ROLE lease_mover SET idle_in_transaction_session_timeout = $$30s$$;
GRANT CONNECT ON DATABASE :"db" TO lease_mover_x;
SQL'
echo "the mover roles exist in the database of compose project '$project'"
