#!/usr/bin/env bash
# LOCAL TEST on the stand-in host: scripts that were cut off, and answers that could not be read.
# It replaces the database and the store of the test project, so it runs last.
#   again.sh <directory with the sets> <private key on the disk> <private key in memory>
set -uo pipefail
. "$(dirname "$0")/../bin/lib.sh"; set +e
sets="$1"; offline="$2"; key="$3"; bin="$ROOT/deploy/bin"; failed=0
ok() { local name="$1"; shift; if "$@" > /tmp/again.log 2>&1; then echo "pass  $name"; else echo "FAIL  $name"; tail -n 3 /tmp/again.log; failed=1; fi; }
not() { ! "$@"; }

# --- what cannot be read is not "ready", "empty" or "the same"
# The answers of "compose ps" are given here; the list of the expected services is the real one.
eval "real_$(declare -f compose)"
all_run() { real_compose config --services | sed 's/$/ running /'; }
answers() { (state="$1"; compose() { [ "$1" = ps ] && { eval "$state"; return; }; real_compose "$@"; }; wait_ready 12); }
ok "control: every service runs: ready" answers all_run
ok "a state that cannot be read is not ready" not answers false
ok "no service at all is not ready" not answers true
ok "one service that is missing is not ready" not answers "all_run | grep -v '^worker '"
mkdir -p /tmp/closed && chmod 0311 /tmp/closed
sed 's|^cd /store|cd /tmp/closed|' "$ROOT/deploy/store.sh" > /tmp/store.sh; chmod 0644 /tmp/store.sh
as_nobody() { setpriv --reuid 65534 --regid 65534 --clear-groups sh /tmp/store.sh "$1"; }
ok "a store that cannot be read is an error" not as_nobody list
ok "the same for its hashes" not as_nobody hashes
chmod 0755 /tmp/closed
ok "an empty store is no error" as_nobody list
: > /tmp/empty.env
ok "a release file without images is refused" not "$bin/build-images.sh" --check /tmp/empty.env
ok "a release file that is missing is refused" not "$bin/build-images.sh" --check /tmp/none.env
other_image() { LEASE_IMAGE_API=other:latest "$bin/check-config.sh"; }
ok "another image in the environment is refused" not other_image

# --- a secret with a second line
vault="$FAKE_OCI/vault/LEASE_DB_MAINT_PASSWORD"; cp "$vault" /dev/shm/kept
printf '\nx' >> "$vault"
ok "a password with a second line is refused" not "$bin/fetch-secrets.sh"
cp /dev/shm/kept "$vault"; rm -f /dev/shm/kept

# --- a rotation while the database is down, then again
for name in LEASE_DB_MAINT_PASSWORD LEASE_DB_SUPERUSER_PASSWORD; do
  openssl rand -hex 24 | tr -d '\n' > "$FAKE_OCI/vault/$name"
  compose stop db > /dev/null 2>&1
  ok "$name: a rotation without the database fails" not "$bin/rotate.sh" "$name"
  compose start db > /dev/null 2>&1
  for _ in $(seq 30); do compose exec -T db pg_isready -q < /dev/null && break; sleep 1; done
  ok "$name: another rotation waits for it" not "$bin/rotate.sh" LEASE_DB_APP_PASSWORD
  ok "$name: run again, it finishes" "$bin/rotate.sh" "$name"
  ok "$name: nothing of it is left" test ! -e "$LEASE_SECRETS_DIR/.rotating-$name"
done
works() { printf '%s\n' "$(cat "$LEASE_SECRETS_DIR/LEASE_DB_SUPERUSER_PASSWORD")" | compose exec -T db sh -c 'IFS= read -r PGPASSWORD; export PGPASSWORD; psql -h 127.0.0.1 "sslmode=require user=postgres dbname=$LEASE_DB_NAME" -qAtc "SELECT 1"'; }
ok "the superuser's new password works" works
ok "the key of the certificate, unchanged: only the services" "$bin/rotate.sh" LEASE_TLS_KEY

# --- a rotation that breaks while a service is made again: this "docker" removes the API and fails
real_docker="$(command -v docker)"; mkdir -p /tmp/shim
api_runs() { compose ps --services --status running | grep -qx api; }
cat > /tmp/shim/docker <<SHIM
#!/bin/sh
case "\$*" in *"--force-recreate api") "$real_docker" ps -q --filter label=com.docker.compose.project=$LEASE_PROJECT --filter label=com.docker.compose.service=api | xargs "$real_docker" rm --force; exit 1 ;; esac
exec "$real_docker" "\$@"
SHIM
chmod 0755 /tmp/shim/docker
broken() { PATH="/tmp/shim:$PATH" "$@"; }
openssl rand -hex 24 | tr -d '\n' > "$FAKE_OCI/vault/LEASE_DB_APP_PASSWORD"
ok "a rotation that breaks at the API fails" not broken "$bin/rotate.sh" LEASE_DB_APP_PASSWORD
ok "(the API is gone)" not api_runs
ok "run again, it finishes" "$bin/rotate.sh" LEASE_DB_APP_PASSWORD
ok "and the API runs again" api_runs

# --- a restore that breaks before it began. This "docker" answers for an empty machine whose
# services cannot be stopped, or on which somebody writes until they are.
id="$(ls "$sets" | tail -n 1)"
cat > /tmp/shim/docker <<'SHIM'
#!/bin/sh
echo "$*" >> /tmp/shim/calls
case "$*" in
  *"ps --all --services") printf 'db\napi\n' ;;
  *" stop api") [ "$(cat /tmp/shim/case)" = late ] || exit 1; touch /tmp/shim/stopped ;;
  *"dump.sh people") if [ -e /tmp/shim/stopped ]; then echo "1 0"; else echo "0 0"; fi ;;
  *"store-tool list") ;;
  *) exit 1 ;;
esac
SHIM
for case in unstoppable late; do
  echo "$case" > /tmp/shim/case; rm -f /tmp/shim/calls /tmp/shim/stopped; cp "$offline" "$key"
  ok "restore, $case: refused" not broken "$bin/restore.sh" "$sets" "$id" "$key"
  ok "restore, $case: it came to the stop" grep -q ' stop api$' /tmp/shim/calls
  ok "restore, $case: no mark, so the next run checks again" test ! -e "$unfinished"
  ok "restore, $case: nothing was written" not grep -Eq 'dump.sh restore|unpack' /tmp/shim/calls
done
rm -rf /tmp/shim

# --- a restore that was cut off
printf '%s\n' "$id" > "$unfinished"
ok "the application does not start on half a restore" not "$bin/start.sh"
ok "nor is it backed up" not "$bin/backup.sh"
ok "nor is a secret rotated" not "$bin/rotate.sh" LEASE_TLS_KEY
ok "nor is a release rolled back" not "$bin/release.sh" --rollback
half() { compose run --rm -T --entrypoint sh store-tool -c 'cd /store && one="$(ls | head -n 1)" && chmod u+w "$one" && : > "$one"' < /dev/null; }
ok "(half a file in the store)" half
cp "$offline" "$key"
ok "another set is refused" not "$bin/restore.sh" "$sets" another-set "$key"
ok "the key is deleted then, too" test ! -e "$key"
cp "$offline" "$key"
ok "the same set again: restored, every PDF whole" "$bin/restore.sh" "$sets" "$id" "$key"
ok "the restore is finished" test ! -e "$unfinished"
ok "the application starts" "$bin/start.sh"

# --- a release after one that failed
{ echo "# the one that worked"; cat "$RELEASE"; } > "$LEASE_ETC/release.previous.env"
touch "$LEASE_STATE_DIR/release.unproven"; cp "$RELEASE" /tmp/next.env
# Its last check names the stand-in scanner, so here no release can pass: it runs, and stays unproven.
"$bin/release.sh" /tmp/next.env > /tmp/release.log 2>&1
ok "a release after one that failed: started and checked" test "$(grep -c '^pass' /tmp/release.log) $(grep -c '^FAIL' /tmp/release.log)" = "4 1"
ok "the release to go back to is the one that worked" grep -q 'the one that worked' "$LEASE_ETC/release.previous.env"
ok "a release that did not pass its checks is not taken as good" test -e "$LEASE_STATE_DIR/release.unproven"
exit "$failed"
