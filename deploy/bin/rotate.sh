#!/usr/bin/env bash
# After a new version of ONE secret was made in the vault: reads the secrets again, sets the
# password on the database role when it is one, and recreates the services that use it (7.3).
#   rotate.sh LEASE_DB_APP_PASSWORD
. "$(dirname "$0")/lib.sh"
name="${1:?usage: rotate.sh <name of a secret>}"
secret_names | grep -qx "$name" || die "$name is not in deploy/secrets.list"
only_one 5
declare -A role=(
  [LEASE_DB_SUPERUSER_PASSWORD]=postgres [LEASE_DB_MIGRATOR_PASSWORD]=lease_migrator
  [LEASE_DB_APP_PASSWORD]=lease_app [LEASE_DB_MAINT_PASSWORD]=lease_maint
  [LEASE_DB_INGEST_PASSWORD]=lease_ingest [LEASE_DB_BOOTSTRAP_PASSWORD]=lease_bootstrap
  [LEASE_DB_FETCH_PASSWORD]=lease_fetch [LEASE_DB_MOVER_PASSWORD]=lease_mover)
before="$(sha256sum < "$LEASE_SECRETS_DIR/$name")"
superuser="$(cat "$LEASE_SECRETS_DIR/LEASE_DB_SUPERUSER_PASSWORD")"
"$ROOT/deploy/bin/fetch-secrets.sh"
[ "$before" != "$(sha256sum < "$LEASE_SECRETS_DIR/$name")" ] || die "the vault still gives the old value"
if [ -n "${role[$name]:-}" ]; then
  # Two lines on standard input: the superuser's password as it was, and the new one.
  { printf '%s\n' "$superuser"; cat "$LEASE_SECRETS_DIR/$name"; echo; } |
    compose exec -T db sh /lease/dump.sh set-password "${role[$name]}" ||
    die "the role was not changed; put the old version back in the vault and run this again"
fi
mapfile -t users < <(compose config --format json |
  jq -r --arg name "$name" '.services | to_entries[] | select(any(.value.secrets[]?; .source == $name)) | .key')
running="$(compose ps --services --status running)"
for service in "${users[@]}"; do
  grep -qx "$service" <<< "$running" || continue
  compose up --detach --no-deps --force-recreate "$service"
done
wait_ready 300 || die "a service is not healthy"
say "$name is rotated: ${users[*]}"
