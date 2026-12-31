#!/usr/bin/env bash
# Restores one backup set into THIS deployment (runbook, "The machine is gone").
#   restore.sh <directory with the downloaded sets> <set id> <private key file>
# The directory holds <set id>/... as in the bucket: the set itself and every set its manifest
# names under "restore". Refused when the database already holds a contract or a person. When it
# was cut off, run it again with the SAME set (the key has to be put into memory again): it starts
# from the beginning. start.sh refuses until the comparison at the end has passed.
# The private key must be in memory (/run). It is deleted from there at the end.
. "$(dirname "$0")/lib.sh"
sets="${1:?directory}"; id="${2:?set id}"; identity="${3:?private key file}"
claim_key "$identity"
# On this machine only while this runs, whether it succeeds or not (Architect, 2026-12-31).
trap 'rm -f "$identity"' EXIT
only_one 5
open() { [ -s "$sets/$1" ] || die "$1 is missing"; age --decrypt --identity "$identity" "$sets/$1"; }

manifest="$(open "$id/manifest.json.age")" || die "the set $id has no readable manifest: it is not complete"
mapfile -t chain < <(jq -r '.restore[]' <<< "$manifest")
[ "${chain[-1]}" = "$id" ] || die "the manifest does not belong to this set"
[ -s "$sets/${chain[0]}/store-full.tar.age" ] || die "the full copy ${chain[0]} is missing"
for one in "${chain[@]:1}"; do [ -s "$sets/$one/store-increment.tar.age" ] || die "the increment $one is missing"; done

nothing_here() {
  local people stored
  people="$(compose exec -T db sh /lease/dump.sh people < /dev/null)" || die "the database could not be read: nothing was changed$1"
  [ "$people" = "0 0" ] || die "this database already holds contracts or people: nothing was changed$1"
  stored="$(compose run --rm -T store-tool list < /dev/null)" || die "the store could not be read: nothing was changed$1"
  [ -z "$stored" ] || die "the store is not empty: nothing was changed$1"
}
stop_services() {
  local services
  services="$(compose ps --all --services)" || die "the services could not be listed: nothing was changed"
  services="$(grep -vx db <<< "$services" || true)"
  # shellcheck disable=SC2086  # a list of service names
  [ -z "$services" ] || compose stop $services || die "the services could not be stopped: nothing was restored"
}

unpack=unpack
if [ -e "$unfinished" ]; then
  # Only what that restore itself wrote is here: the checks below passed before it began.
  [ "$(cat "$unfinished")" = "$id" ] || die "a restore of $(cat "$unfinished") was cut off: finish it with that set"
  unpack="unpack-again"
  say "the restore of $id was cut off: it starts again"
  stop_services
else
  # Before the stop: a restore started by mistake must not take a running application down. After
  # it once more: only now can nothing be written any more, and only then is the mark set that lets
  # a second run replace what is here.
  nothing_here ""
  stop_services
  nothing_here " (the services are stopped: start.sh starts them)"
  printf '%s\n' "$id" > "$unfinished"
fi

say "restoring the database"
open "$id/db.dump.age" | compose exec -T db sh /lease/dump.sh restore
for one in "${chain[@]}"; do
  kind=increment; [ "$one" != "${chain[0]}" ] || kind=full
  say "restoring the PDFs of $one ($kind)"
  open "$one/store-$kind.tar.age" | compose run --rm -T store-tool "$unpack"
done
"$ROOT/deploy/bin/compare.sh" <(jq .database <<< "$manifest")
rm -f "$unfinished"
say "restored, and the private key is deleted from this machine. Next: start.sh"
