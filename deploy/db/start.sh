#!/bin/sh
# Starts PostgreSQL in production. The server refuses a key file that others could read, so the
# key is copied into memory with the owner it wants. Then the image's own entrypoint.
set -eu
# /run is an empty memory file system: the socket directory is made again, as in the image.
install -d -o postgres -g postgres -m 3777 /run/postgresql
install -d -o postgres -g postgres -m 0700 /run/lease-tls
install -o postgres -g postgres -m 0600 /lease-tls/server.key /run/lease-tls/server.key
install -o postgres -g postgres -m 0600 /lease-tls/server.crt /run/lease-tls/server.crt
# The passwords are needed once, by the bootstrap of an empty data directory
# (docker/postgres/initdb/10-bootstrap.sh), and are not given to a running server.
if [ ! -s "${PGDATA:-/var/lib/postgresql/data}/PG_VERSION" ]; then
  for file in /run/secrets/LEASE_*; do
    value=$(cat "$file")
    [ -n "$value" ] || { echo "the secret ${file##*/} is empty" >&2; exit 1; }
    export "${file##*/}=$value"
  done
  export POSTGRES_PASSWORD="$LEASE_DB_SUPERUSER_PASSWORD"
fi
exec docker-entrypoint.sh "$@"
