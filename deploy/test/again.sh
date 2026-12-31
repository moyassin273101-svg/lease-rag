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
blind() { (code="$1"; compose() { return "$code"; }; wait_ready 7); }
ok "a state that cannot be read is not ready" not blind 1
ok "no service at all is not ready" not blind 0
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

# --- a restore that was cut off
id="$(ls "$sets" | tail -n 1)"
printf '%s\n' "$id" > "$unfinished"
ok "the application does not start on half a restore" not "$bin/start.sh"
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
