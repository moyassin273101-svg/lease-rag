# shellcheck shell=bash
# Shared by the scripts of this directory (sourced, never run). Settings and release file are
# read here; no script takes a secret as an argument or prints one.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LEASE_ETC="${LEASE_ETC:-/etc/lease-rag}"
SETTINGS="$LEASE_ETC/settings.env"
RELEASE="$LEASE_ETC/release.env"
export ROOT

say() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*" >&2; }
die() { say "STOPPED: $*"; exit 1; }

[ -r "$SETTINGS" ] || die "$SETTINGS is missing (copy deploy/settings.env.example)"
set -a
# shellcheck disable=SC1090
. "$SETTINGS"
set +a
: "${LEASE_STATE_DIR:?}" "${LEASE_SECRETS_DIR:?}" "${LEASE_DB_TLS_DIR:?}"

# Docker Compose on the production file (by hand: compose.sh). LEASE_PROJECT: the restore test uses
# a project of its own. LEASE_TEST_OVERRIDE is for the local test of this package only
# (deploy/test): it may replace the scanner, so verify.sh fails while it is set.
compose() {
  local files=(-f "$ROOT/compose.prod.yaml")
  [ -z "${LEASE_TEST_OVERRIDE:-}" ] || files+=(-f "$LEASE_TEST_OVERRIDE")
  docker compose --project-name "${LEASE_PROJECT:-lease-rag-prod}" --project-directory "$ROOT" --env-file "$SETTINGS" --env-file "$RELEASE" "${files[@]}" "$@"
}

# One at a time: start, release, backup and restore must not run into each other.
only_one() {
  mkdir -p "$LEASE_STATE_DIR"
  exec 9> "$LEASE_STATE_DIR/lock"
  flock --wait "${1:-5}" 9 || die "another script of this package is running"
}

# The private key of the backups is used by one run at a time, and that run deletes it. Descriptor
# 7 stays open in the scripts this one starts, so restore-test.sh passes the claim to restore.sh.
claim_key() { # file
  [ "$(stat --file-system --format=%T "$1")" = tmpfs ] || die "the private key must be in memory (/run), not on a disk"
  [ "${LEASE_KEY_CLAIMED:-}" != "$1" ] || return 0
  exec 7< "$1"
  flock --nonblock 7 || die "another run uses this private key and will delete it"
  export LEASE_KEY_CLAIMED="$1"
}

# There while a restore has begun and has not passed its comparison (restore.sh).
# shellcheck disable=SC2034  # used by the scripts that source this
unfinished="$LEASE_STATE_DIR/restore.unfinished"
not_half_restored() { [ ! -e "$unfinished" ] || die "a restore of $(cat "$unfinished") has not finished: run restore.sh again"; }

# Waits until every expected service runs and is healthy, twice in a row 5 seconds apart (a
# container that starts and stops again is caught). Not compose's own --wait: some versions
# refuse services without a health check.
#   wait_ready <seconds> [service...]     without names: every service of the compose file
wait_ready() {
  local limit=$((SECONDS + $1)) good=0 waiting="" services expected one
  shift
  expected="$*"
  [ -n "$expected" ] || expected="$(compose config --services)" || expected=""
  [ -n "$expected" ] || { say "not ready: the list of services could not be read"; return 1; }
  while [ "$SECONDS" -lt "$limit" ]; do
    # No answer is not "ready", and neither is a list in which a service is missing.
    if ! services="$(compose ps --all --format '{{.Service}} {{.State}} {{.Health}}')"; then waiting="the state could not be read"
    else
      waiting=""
      for one in $expected; do
        grep -Eq "^$one running (healthy)?\$" <<< "$services" || waiting+="$one "
      done
    fi
    if [ -z "$waiting" ]; then good=$((good + 1)); else good=0; fi
    [ "$good" -lt 2 ] || return 0
    sleep 5
  done
  say "not ready: $waiting"
  return 1
}

# The migrations of an API image that this database does not have, one name a line. The list is
# the image's own: it is what will run. An empty database has none applied: all are listed.
pending_migrations() {
  local applied
  applied="$(compose exec -T db sh /lease/dump.sh migrations < /dev/null)" || return 1
  docker run --rm --network none --entrypoint sh "$1" -c 'cd /app/migrations && ls *.sql' |
    awk -v applied="$applied" 'BEGIN { split(applied, a, /[ \n]+/); for (i in a) if (a[i] != "") have[a[i] + 0] = 1 }
      !(substr($0, 1, 4) + 0 in have)'
}

secret_names() { awk '!/^#/ && NF == 2 { print $1 }' "$ROOT/deploy/secrets.list"; }
