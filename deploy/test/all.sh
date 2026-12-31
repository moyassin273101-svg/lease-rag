#!/usr/bin/env bash
# LOCAL TEST of the whole package, from nothing to nothing (about 7 minutes): see local.sh.
#   deploy/test/all.sh <release.env> <directory with synthetic PDFs>
set -uo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.." || exit 1
release="${1:?release.env}"; pdfs="${2:?directory with synthetic PDFs}"
local=(bash deploy/test/local.sh)
disk=/var/lib/docker/volumes/lease-prodhost-disk/_data
memory=/var/lib/docker/volumes/lease-prodhost-memory/_data
site="https://lease.synthetic.example:${LEASE_TEST_PORT:-18443}"
failed=0
# The exit code of the step itself is kept: with pipefail, "|| true" after the pipe would hide it.
step() {
  echo "== $1"; shift
  local code
  "$@" < /dev/null 2>&1 | grep -E '^(pass|FAIL|by hand|present|skipped|MISSING|NO DIGEST)|STOPPED|PASSED|ALARM| started$|complete'
  code="${PIPESTATUS[0]}"
  [ "$code" = 0 ] || { echo "== FAILED (exit $code)"; failed=1; }
}
on() { "${local[@]}" run "$@"; }

# 3: something was there before, and it is not this test's to remove.
"${local[@]}" setup "$release"; code=$?
[ "$code" != 3 ] || exit 1
trap '"${local[@]}" down' EXIT
[ "$code" = 0 ] || exit 1
step "start" on deploy/bin/start.sh
# The one failure allowed is the line that says a stand-in replaces the scanner; Docker Desktop
# has swap on, a server has not.
echo "== verify"; on deploy/bin/verify.sh < /dev/null > /tmp/verify.txt 2>&1
grep -E '^(FAIL|by hand)' /tmp/verify.txt; echo "$(grep -c '^pass' /tmp/verify.txt) checks passed"
# It came to its end: a run that broke off has no last line.
tail -n 1 /tmp/verify.txt | grep -q 'check(s) FAILED$' || { echo "FAIL  verify.sh did not finish"; failed=1; }
! grep '^FAIL' /tmp/verify.txt | grep -qv 'TEST override\|no swap' || failed=1

tar -C "$pdfs" -cf - . | docker exec -i lease-prodhost sh -c "mkdir -p $disk/pdf && tar -xf - -C $disk/pdf"
docker exec -i -w "$disk/app" lease-prodhost bash -s > /dev/null 2>&1 <<'HOST'
. deploy/bin/lib.sh
deploy/bin/tool.sh bootstrap administrator --email first-admin@synthetic.invalid --display-name "Synthetic Admin" < /dev/null
deploy/bin/tool.sh bootstrap grant-read-all --email first-admin@synthetic.invalid < /dev/null
# The temporary password is shown on a terminal only.
script -qec "deploy/bin/tool.sh bootstrap set-password --email first-admin@synthetic.invalid --login-name admin" /dev/null < /dev/null |
  sed -n 's/.*change it at login): //p' | tr -d '\r\n' > /dev/shm/temporary
HOST
step "a person's way through the application" on bash -c "python deploy/test/journey.py $site $disk/etc/tls.crt \"\$(cat /dev/shm/temporary)\" $disk/pdf; code=\$?; rm -f /dev/shm/temporary; exit \$code"
step "backup, full" on deploy/bin/backup.sh
step "backup, increment" on deploy/bin/backup.sh
step "images of the release file" on deploy/bin/fetch-images.sh "$disk/etc/release.env"
sets="$disk/oracle/bucket/lease-rag-backup-ruh"; key="$memory/lease-rag/backup.key"
step "restore test" on bash -c "cp $disk/offline/backup.key $key; deploy/bin/restore-test.sh $sets \$(ls $sets | tail -n 1) $key"
step "the private key after it" on bash -c "[ ! -e $key ] && echo 'pass  deleted after a restore test' || { echo 'FAIL  the private key is still there'; exit 1; }"
step "the private key after a failed one, and on a disk" on bash -c "cp $disk/offline/backup.key $key
if deploy/bin/restore-test.sh $sets no-such-set $key 2> /dev/null; then echo 'FAIL  an unknown set was accepted'; exit 1; fi
[ ! -e $key ] && echo 'pass  deleted after a failed restore test' || { echo 'FAIL  the private key is still there'; exit 1; }
if deploy/bin/restore-test.sh $sets no-such-set $disk/offline/backup.key 2> /dev/null; then exit 1; fi
[ -e $disk/offline/backup.key ] && echo 'pass  a key on a disk is refused and left alone'"
step "monitoring, all well: no alarm" on python3 deploy/monitoring/monitor.py run
# Three alarms for real: old backups, a stopped mover, an application that does not answer. The
# history is written back in time, so that rules of 3 and 10 minutes need no waiting.
echo "== monitoring, made to fail"
# shellcheck disable=SC2016  # expanded on the stand-in host
on bash -c '. deploy/bin/lib.sh
date -u -d "-27 hours" +%s > "$LEASE_STATE_DIR/last-success"; date -u -d "-9 days" +%s > "$LEASE_STATE_DIR/last-full"
compose stop mover api
python3 - <<PY
import json, os, time
now = time.time()
bad = {"application_ready": 0.0, "mover_blocked": 1.0}
json.dump([{"at": now - 60 * n, "values": bad} for n in range(12, 0, -1)], open(os.environ["LEASE_STATE_DIR"] + "/monitor.json", "w"))
PY
python3 deploy/monitoring/monitor.py run 2>&1 | grep ALARM | sort > /tmp/alarms; cat /tmp/alarms
for name in backup-old full-copy-old not-answering uploads-blocked; do grep -qx "ALARM $name" /tmp/alarms || { echo "FAIL  $name did not fire"; exit 1; }; done
compose start mover api' < /dev/null 2> /dev/null || failed=1
(step "proxy with a stub API" on deploy/test/proxy.sh > /tmp/proxy.txt; ! grep -q FAIL /tmp/proxy.txt) & proxy=$!
echo "== firewall"
docker run --rm -i --user 0:0 --network none --cap-add NET_ADMIN --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
  --sysctl net.ipv4.ip_forward=1 lease-rag-prodhost:local sh -c 'mkdir /w && tar -xf - -C /w && bash /w/deploy/test/firewall.sh' < <(tar -cf - deploy) | grep -v '^firewall' || failed=1
wait "$proxy" || failed=1
cat /tmp/proxy.txt
step "rotation of two passwords" on deploy/test/rotate.sh
step "cut off and run again" on deploy/test/again.sh "$sets" "$disk/offline/backup.key" "$key"
[ "$failed" = 0 ] || { echo "SOMETHING FAILED"; exit 1; }
echo "ALL PASSED (but for the scanner, which is a stand-in)"
