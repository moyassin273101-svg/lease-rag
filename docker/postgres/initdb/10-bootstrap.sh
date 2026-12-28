#!/bin/sh
# One-time bootstrap of the Lease-RAG development database. Runs as the PostgreSQL superuser,
# once, when the data volume is created (docker-entrypoint-initdb.d). Nothing else uses the
# superuser. Design: docs/design/phase3a-plan.md sections 3 and 4.
#
# Role passwords arrive as environment variables from the git-ignored .env.dev and are passed to
# psql as variables; statement logging is switched off for this session so they are not logged.
set -eu

: "${LEASE_DB_NAME:?}" "${LEASE_DB_MIGRATOR_PASSWORD:?}" "${LEASE_DB_APP_PASSWORD:?}" "${LEASE_DB_MAINT_PASSWORD:?}"
: "${LEASE_DB_INGEST_PASSWORD:?}" "${LEASE_DB_BOOTSTRAP_PASSWORD:?}" "${LEASE_DB_FETCH_PASSWORD:?}"
: "${LEASE_DB_MOVER_PASSWORD:?}"

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v db="$LEASE_DB_NAME" \
  -v migrator_pw="$LEASE_DB_MIGRATOR_PASSWORD" \
  -v app_pw="$LEASE_DB_APP_PASSWORD" \
  -v maint_pw="$LEASE_DB_MAINT_PASSWORD" \
  -v ingest_pw="$LEASE_DB_INGEST_PASSWORD" \
  -v bootstrap_pw="$LEASE_DB_BOOTSTRAP_PASSWORD" \
  -v fetch_pw="$LEASE_DB_FETCH_PASSWORD" \
  -v mover_pw="$LEASE_DB_MOVER_PASSWORD" <<'SQL'
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SET log_min_duration_statement = -1;

-- Roles. Privileges belong to NOLOGIN group roles; login roles are members and hold nothing.
CREATE ROLE lease_db_owner      NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_authz_definer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_maint_definer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_app_rw        NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_maint_x       NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_ingest_rw     NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_fetch_x       NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
-- P-23 (docs/design/p23-uploads-design.md): the mover of uploaded files.
CREATE ROLE lease_mover_x       NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
-- Phase 3b (docs/design/phase3b-plan.md section 2): job functions, first-administrator procedure.
CREATE ROLE lease_ingest_definer    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_bootstrap_definer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
CREATE ROLE lease_bootstrap_x       NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;

CREATE ROLE lease_migrator LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'migrator_pw';
CREATE ROLE lease_app      LOGIN INHERIT   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'app_pw';
CREATE ROLE lease_maint    LOGIN INHERIT   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'maint_pw';
-- The loader (ingestion Stage B). Its privileges are job-scoped (phase3b-plan.md section 7).
CREATE ROLE lease_ingest   LOGIN INHERIT   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'ingest_pw';
-- The first-administrator tool only. In production its password exists only in the operator's
-- environment while the procedure runs.
CREATE ROLE lease_bootstrap LOGIN INHERIT  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'bootstrap_pw';
-- The fetcher (Phase 4): EXECUTE on ingest.enqueue_document only (migration 0019). In
-- development it is the registration tool's login.
CREATE ROLE lease_fetch    LOGIN INHERIT   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'fetch_pw';
-- The mover (P-23): EXECUTE on three ingest functions only (migration 0037), no table grant.
-- It scans an uploaded file and moves it from the quarantine into the store.
CREATE ROLE lease_mover    LOGIN INHERIT   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION
  PASSWORD :'mover_pw';

-- The migrator works only through SET ROLE (NOINHERIT: it holds nothing by itself).
GRANT lease_db_owner TO lease_migrator WITH INHERIT FALSE, SET TRUE;
-- The owner hands functions to the definer roles (ALTER FUNCTION ... OWNER TO needs SET ROLE).
GRANT lease_authz_definer TO lease_db_owner WITH INHERIT FALSE, SET TRUE;
GRANT lease_maint_definer TO lease_db_owner WITH INHERIT FALSE, SET TRUE;
GRANT lease_ingest_definer TO lease_db_owner WITH INHERIT FALSE, SET TRUE;
GRANT lease_bootstrap_definer TO lease_db_owner WITH INHERIT FALSE, SET TRUE;
GRANT lease_app_rw    TO lease_app    WITH INHERIT TRUE, SET FALSE;
GRANT lease_maint_x   TO lease_maint  WITH INHERIT TRUE, SET FALSE;
GRANT lease_ingest_rw TO lease_ingest WITH INHERIT TRUE, SET FALSE;
GRANT lease_fetch_x   TO lease_fetch  WITH INHERIT TRUE, SET FALSE;
GRANT lease_mover_x   TO lease_mover  WITH INHERIT TRUE, SET FALSE;
GRANT lease_bootstrap_x TO lease_bootstrap WITH INHERIT TRUE, SET FALSE;

-- Per-role settings. All application SQL is schema-qualified.
ALTER ROLE lease_app SET search_path = pg_catalog;
ALTER ROLE lease_app SET statement_timeout = '5s';
ALTER ROLE lease_app SET lock_timeout = '2s';
ALTER ROLE lease_app SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE lease_maint SET search_path = pg_catalog;
ALTER ROLE lease_maint SET statement_timeout = '30s';
ALTER ROLE lease_maint SET lock_timeout = '5s';
ALTER ROLE lease_maint SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE lease_migrator SET search_path = pg_catalog;
ALTER ROLE lease_migrator SET statement_timeout = '5min';
ALTER ROLE lease_migrator SET lock_timeout = '10s';
ALTER ROLE lease_migrator SET idle_in_transaction_session_timeout = '5min';
ALTER ROLE lease_ingest SET search_path = pg_catalog;
ALTER ROLE lease_ingest SET statement_timeout = '30s';
ALTER ROLE lease_ingest SET lock_timeout = '5s';
ALTER ROLE lease_ingest SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE lease_bootstrap SET search_path = pg_catalog;
ALTER ROLE lease_bootstrap SET statement_timeout = '30s';
ALTER ROLE lease_bootstrap SET lock_timeout = '5s';
ALTER ROLE lease_bootstrap SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE lease_fetch SET search_path = pg_catalog;
ALTER ROLE lease_fetch SET statement_timeout = '30s';
ALTER ROLE lease_fetch SET lock_timeout = '5s';
ALTER ROLE lease_fetch SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE lease_mover SET search_path = pg_catalog;
ALTER ROLE lease_mover SET statement_timeout = '30s';
ALTER ROLE lease_mover SET lock_timeout = '5s';
ALTER ROLE lease_mover SET idle_in_transaction_session_timeout = '30s';

CREATE DATABASE :"db" OWNER lease_db_owner ENCODING 'UTF8';

-- No access by default, to this database or to the maintenance databases.
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO lease_migrator, lease_app_rw, lease_maint_x, lease_ingest_rw, lease_bootstrap_x, lease_fetch_x, lease_mover_x;

\connect :"db"
SET log_statement = 'none';

REVOKE ALL ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA app     AUTHORIZATION lease_db_owner;
CREATE SCHEMA authz   AUTHORIZATION lease_db_owner;
CREATE SCHEMA maint   AUTHORIZATION lease_db_owner;
CREATE SCHEMA migrate AUTHORIZATION lease_db_owner;
CREATE SCHEMA ext     AUTHORIZATION lease_db_owner;

-- pgvector is installed now and not used before Phase 4. Extensions are created by the
-- superuser here, never by a migration.
CREATE EXTENSION vector WITH SCHEMA ext;

-- New objects get no grants automatically: every grant is a line in a reviewed migration.
ALTER DEFAULT PRIVILEGES FOR ROLE lease_db_owner, lease_authz_definer, lease_maint_definer,
  lease_ingest_definer, lease_bootstrap_definer
  REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE lease_db_owner, lease_authz_definer, lease_maint_definer,
  lease_ingest_definer, lease_bootstrap_definer
  REVOKE USAGE ON TYPES FROM PUBLIC;
SQL
