#!/usr/bin/env bash
# The restore test (docs/design/deployment-plan.md section 8.3): a backup counts only after this
# passed. Restores one set into a throwaway project without any network, compares it with the
# manifest, checks every PDF, starts the application against it, logs a synthetic user in, and
# removes everything again. The running application is not touched.
#   restore-test.sh <directory with the downloaded sets> <set id> <private key file>
. "$(dirname "$0")/lib.sh"
sets="$(realpath "${1:?directory}")"; id="${2:?set id}"; identity="$(realpath "${3:?private key file}")"
# The private key is on the server only while this runs (Architect, 2026-12-31): it must be in
# memory, and it is deleted at the end, whether the test passed or not.
[ "$(stat --file-system --format=%T "$identity")" = tmpfs ] || die "the private key must be in memory (/run), not on a disk"
trap 'rm -f "$identity"' EXIT
started="$(date +%s)"
live="${LEASE_PROJECT:-lease-rag-prod}"
export LEASE_PROJECT="$live-restore"
export LEASE_TEST_OVERRIDE="$ROOT/deploy/restore-test.yaml"
export LEASE_DB_SHARED_BUFFERS=256MB

# Its own state, passwords and certificate, all in memory and thrown away.
memory="$(dirname "$LEASE_SECRETS_DIR")/restore-test"
[ ! -e "$memory" ] || die "$memory exists: another restore test is running, or remove it"
install -d -m 0711 "$memory" "$memory/etc"
[ "$(stat --file-system --format=%T "$memory")" = tmpfs ] || { rm -rf "$memory"; die "$memory is not in memory"; }
cleanup() {
  rm -f "$identity" && say "the private key was deleted from this machine"
  compose --profile tools down --volumes --timeout 5 > /dev/null 2>&1 || say "clean up by hand: project $LEASE_PROJECT"
  rm -rf "$memory"
}
trap cleanup EXIT
[ -z "$(docker volume ls --quiet --filter "label=com.docker.compose.project=$LEASE_PROJECT")" ] ||
  die "volumes of an earlier restore test exist: look at them first"

export LEASE_SECRETS_DIR="$memory/secrets" LEASE_DB_TLS_DIR="$memory/db-tls" LEASE_STATE_DIR="$memory/state"
install -d -m 0711 "$LEASE_SECRETS_DIR"; install -d "$LEASE_STATE_DIR"
while read -r name; do
  openssl rand -hex 24 > "$LEASE_SECRETS_DIR/$name"
  chmod 0400 "$LEASE_SECRETS_DIR/$name"; chown 10001:10001 "$LEASE_SECRETS_DIR/$name"
done < <(secret_names)
# The scripts below read the settings file again: this one says where the throwaway files are.
cp "$SETTINGS" "$memory/etc/settings.env"
{ echo; for name in LEASE_SECRETS_DIR LEASE_DB_TLS_DIR LEASE_STATE_DIR LEASE_DB_SHARED_BUFFERS; do
  printf '%s=%s\n' "$name" "${!name}"; done; } >> "$memory/etc/settings.env"
cp "$RELEASE" "$memory/etc/release.env"
export LEASE_ETC="$memory/etc" SETTINGS="$memory/etc/settings.env" RELEASE="$memory/etc/release.env"
"$ROOT/deploy/bin/db-cert.sh"; rm -f "$LEASE_DB_TLS_DIR/changed"

compose up --detach --wait db
"$ROOT/deploy/bin/restore.sh" "$sets" "$id" "$identity"

say "starting the application against the restored database"
compose run --rm -T --no-deps migrate
compose up --detach --no-deps api
# The check runs inside the API's container; its text is the argument, so standard input is free.
check() { compose exec -T api python -c "$(cat "$ROOT/deploy/bin/login_check.py")" "$1"; }
answers=no
for _ in $(seq 20); do
  if check ping < /dev/null 2> /dev/null; then answers=yes; break; fi
  sleep 2
done
[ "$answers" = yes ] || { compose logs --tail 5 api >&2; die "the application does not answer"; }
# A synthetic person, in this throwaway copy only; the password stays in this shell's memory.
password="$(openssl rand -hex 24)"
printf '%s' "$password" | check prepare | compose exec -T db sh /lease/dump.sh synthetic-user
printf '%s' "$password" | check login
say "RESTORE TEST PASSED: set $id, $(($(date +%s) - started)) seconds"
