#!/usr/bin/env bash
# Restores one backup set into THIS deployment (runbook, "The machine is gone").
#   restore.sh <directory with the downloaded sets> <set id> <private key file>
# The directory holds <set id>/... as in the bucket: the set itself and every set its manifest
# names under "restore". Refused when the database already holds a contract or a person.
# The private key must be in memory (/run). It is deleted from there at the end.
. "$(dirname "$0")/lib.sh"
sets="${1:?directory}"; id="${2:?set id}"; identity="${3:?private key file}"
only_one 5
[ "$(stat --file-system --format=%T "$identity")" = tmpfs ] || die "the private key must be in memory (/run), not on a disk"
# On this machine only while this runs, whether it succeeds or not (Architect, 2026-12-31).
trap 'rm -f "$identity"' EXIT
open() { [ -s "$sets/$1" ] || die "$1 is missing"; age --decrypt --identity "$identity" "$sets/$1"; }

manifest="$(open "$id/manifest.json.age")" || die "the set $id has no readable manifest: it is not complete"
mapfile -t chain < <(jq -r '.restore[]' <<< "$manifest")
[ "${chain[-1]}" = "$id" ] || die "the manifest does not belong to this set"
[ -s "$sets/${chain[0]}/store-full.tar.age" ] || die "the full copy ${chain[0]} is missing"
for one in "${chain[@]:1}"; do [ -s "$sets/$one/store-increment.tar.age" ] || die "the increment $one is missing"; done

[ "$(compose exec -T db sh /lease/dump.sh people)" = "0 0" ] ||
  die "this database already holds contracts or people: nothing was changed"
[ -z "$(compose run --rm -T store-tool list < /dev/null)" ] || die "the store is not empty: nothing was changed"

running="$(compose ps --services --status running | grep -vx db || true)"
# shellcheck disable=SC2086  # a list of service names
[ -z "$running" ] || compose stop $running
say "restoring the database"
open "$id/db.dump.age" | compose exec -T db sh /lease/dump.sh restore
for one in "${chain[@]}"; do
  kind=increment; [ "$one" != "${chain[0]}" ] || kind=full
  say "restoring the PDFs of $one ($kind)"
  open "$one/store-$kind.tar.age" | compose run --rm -T store-tool unpack
done
"$ROOT/deploy/bin/compare.sh" <(jq .database <<< "$manifest")
say "restored, and the private key is deleted from this machine. Next: start.sh"
