#!/usr/bin/env bash
# After a new version of ONE secret was made in the vault: reads the secrets again, sets the
# password on the database role when it is one, and recreates the services that use it (7.3).
#   rotate.sh LEASE_DB_APP_PASSWORD
# When it was cut off, run it again: it repeats every step until all of them have passed. Until
# then the superuser's password as it was before is kept beside the secrets, in memory.
. "$(dirname "$0")/lib.sh"
name="${1:?usage: rotate.sh <name of a secret>}"
secret_names | grep -qx "$name" || die "$name is not in deploy/secrets.list"
only_one 5
declare -A role=(
  [LEASE_DB_SUPERUSER_PASSWORD]=postgres [LEASE_DB_MIGRATOR_PASSWORD]=lease_migrator
  [LEASE_DB_APP_PASSWORD]=lease_app [LEASE_DB_MAINT_PASSWORD]=lease_maint
  [LEASE_DB_INGEST_PASSWORD]=lease_ingest [LEASE_DB_BOOTSTRAP_PASSWORD]=lease_bootstrap
  [LEASE_DB_FETCH_PASSWORD]=lease_fetch [LEASE_DB_MOVER_PASSWORD]=lease_mover)
begun="$LEASE_SECRETS_DIR/.rotating-$name"
for other in "$LEASE_SECRETS_DIR"/.rotating-*; do
  [ ! -e "$other" ] || [ "$other" = "$begun" ] || die "first finish: rotate.sh ${other##*.rotating-}"
done
if [ -e "$begun" ]; then
  say "the rotation of $name was cut off: every step again"
  "$ROOT/deploy/bin/fetch-secrets.sh"
else
  before="$(sha256sum < "$LEASE_SECRETS_DIR/$name")"
  install -m 0400 "$LEASE_SECRETS_DIR/LEASE_DB_SUPERUSER_PASSWORD" "$begun"
  "$ROOT/deploy/bin/fetch-secrets.sh" || { rm -f "$begun"; die "nothing was changed"; }
  # A renewed certificate can keep its key: then only the services are recreated.
  if [ "$name" != LEASE_TLS_KEY ] && [ "$before" = "$(sha256sum < "$LEASE_SECRETS_DIR/$name")" ]; then
    rm -f "$begun"; die "the vault still gives the old value"
  fi
fi
if [ -n "${role[$name]:-}" ]; then
  # Two lines on standard input: the superuser's password, and the new one. The superuser's is the
  # one from before, or, when this step had passed already, the one of now.
  set_password() { printf '%s\n' "$(cat "$1")" "$(cat "$LEASE_SECRETS_DIR/$name")" |
    compose exec -T db sh /lease/dump.sh set-password "${role[$name]}"; }
  set_password "$begun" 2> /dev/null || set_password "$LEASE_SECRETS_DIR/LEASE_DB_SUPERUSER_PASSWORD" ||
    die "the role was not changed; run this again"
fi
mapfile -t users < <(compose config --format json |
  jq -r --arg name "$name" '.services | to_entries[] | select(any(.value.secrets[]?; .source == $name)) | .key')
running="$(compose ps --services --status running)"
for service in "${users[@]}"; do
  grep -qx "$service" <<< "$running" || continue
  compose up --detach --no-deps --force-recreate "$service"
done
wait_ready 300 || die "a service is not healthy; run this again"
rm -f "$begun"
say "$name is rotated: ${users[*]}"
