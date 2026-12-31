#!/usr/bin/env bash
# LOCAL TEST of deploy/bin/rotate.sh on the stand-in host: a new value in the fake vault, then the
# rotation; the old password must stop working and the application must go on.
set -uo pipefail
. "$(dirname "$0")/../bin/lib.sh"; set +e
failed=0
works() { # role, password on standard input
  # shellcheck disable=SC2016  # expanded in the container
  compose exec -T db sh -c 'IFS= read -r PGPASSWORD; export PGPASSWORD; psql -h 127.0.0.1 "sslmode=require user='"$1"' dbname=$LEASE_DB_NAME" -qAtc "SELECT 1"' > /dev/null 2>&1
}
for pair in "LEASE_DB_APP_PASSWORD lease_app" "LEASE_DB_SUPERUSER_PASSWORD postgres"; do
  read -r name role <<< "$pair"
  old="$(cat "$LEASE_SECRETS_DIR/$name")"
  works "$role" <<< "$old" || { echo "FAIL  control: $name works before"; failed=1; }
  openssl rand -hex 24 | tr -d '\n' > "$FAKE_OCI/vault/$name"
  "$ROOT/deploy/bin/rotate.sh" "$name" < /dev/null 2>&1 | grep -E '^[0-9]{2}:'
  [ "${PIPESTATUS[0]}" = 0 ] || { echo "FAIL  rotate.sh $name"; failed=1; }
  if works "$role" <<< "$old"; then echo "FAIL  the old $name still works"; failed=1; else echo "pass  the old $name is refused"; fi
  if works "$role" < <(cat "$LEASE_SECRETS_DIR/$name"; echo); then echo "pass  the new $name works"; else echo "FAIL  the new $name"; failed=1; fi
  # The statement with the new value must not be in the server's log.
  if compose logs --no-color db 2>&1 | grep -qF -- "$(cat "$LEASE_SECRETS_DIR/$name")"; then echo "FAIL  the value is in the log"; failed=1; fi
done
"$ROOT/deploy/bin/verify.sh" --quick < /dev/null | grep -v 'TEST override' | tee /tmp/quick
! grep -q FAIL /tmp/quick || failed=1
[ "$(grep -c '^pass' /tmp/quick)" = 4 ] || { echo "FAIL  verify.sh --quick did not finish"; failed=1; }
exit "$failed"
