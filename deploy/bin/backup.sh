#!/usr/bin/env bash
# One backup set (docs/design/deployment-plan.md section 8.2): the database, the roles, the
# original PDFs (all of them once a week, the new ones on the other nights), and last the
# manifest. Everything is encrypted here, to a public key, and streamed: no copy on the disk.
# A set WITHOUT a manifest is not complete and must not be restored.
#   backup.sh           full copy of the PDFs when the last one is 7 days old or unknown
#   backup.sh --full    full copy now
. "$(dirname "$0")/lib.sh"
[ -s "$LEASE_BACKUP_RECIPIENTS" ] || die "the public key of the backups is missing"
! grep -q 'SECRET KEY' "$LEASE_BACKUP_RECIPIENTS" || die "that is the PRIVATE key: remove it from this machine"
not_half_restored
exec 8> "$LEASE_STATE_DIR/backup.lock"
flock --nonblock 8 || die "a backup is running"

started="$(date -u +%s)"
set_id="$(date -u +%Y%m%dT%H%M%SZ)"
work="$(mktemp -d "$LEASE_STATE_DIR/.backup-XXXXXX")"
trap 'rm -rf "$work"' EXIT

put() { # name; the content on standard input
  age --encrypt --recipients-file "$LEASE_BACKUP_RECIPIENTS" |
    oci os object put --auth instance_principal --region "$LEASE_OCI_REGION" \
      --namespace "$LEASE_OCI_NAMESPACE" --bucket-name "$LEASE_BACKUP_BUCKET" \
      --name "$set_id/$1" --file - --no-overwrite > /dev/null
}
stamp() { printf '%s\n' "$started" > "$work/stamp"; mv "$work/stamp" "$LEASE_STATE_DIR/$1"; }

say "backup $set_id: database"
compose exec -T db sh /lease/dump.sh dump | put db.dump.age
compose exec -T db sh /lease/dump.sh counts > "$work/counts.json"
jq -e '.tables | length > 0' "$work/counts.json" > /dev/null || die "the row counts are missing"
compose exec -T db sh /lease/dump.sh roles | put roles.sql.age

# The database first, the files after it: a file is in the store before its row exists, so
# every document of the dump is in the copy.
compose run --rm -T store-tool list < /dev/null > "$work/now"
last_full="$(cat "$LEASE_STATE_DIR/last-full" 2> /dev/null || echo 0)"
kind=increment
# Half a day less than a week, so the weekly copy does not slip to the eighth night.
if [ "${1:-}" = "--full" ] || [ ! -f "$LEASE_STATE_DIR/store.saved" ] || [ ! -f "$LEASE_STATE_DIR/chain" ] ||
  [ $((started - last_full)) -ge $((7 * 86400 - 43200)) ]; then
  kind=full
  cp "$work/now" "$work/send"
  printf '%s\n' "$set_id" > "$work/chain"
else
  LC_ALL=C comm -13 "$LEASE_STATE_DIR/store.saved" "$work/now" > "$work/send"
  { cat "$LEASE_STATE_DIR/chain"; printf '%s\n' "$set_id"; } > "$work/chain"
fi
say "backup $set_id: $(wc -l < "$work/send") of $(wc -l < "$work/now") PDFs ($kind)"
compose run --rm -T store-tool pack < "$work/send" | put "store-$kind.tar.age"

# Numbers and names of sets only. "restore" is what a restore of this set needs, in order.
jq -n --arg set "$set_id" --arg kind "$kind" --argjson files "$(wc -l < "$work/send")" \
  --argjson store "$(wc -l < "$work/now")" --slurpfile counts "$work/counts.json" \
  --rawfile chain "$work/chain" --rawfile release "$RELEASE" \
  '{set: $set, store_kind: $kind, files_in_this_copy: $files, files_in_store: $store,
    restore: ($chain | split("\n") | map(select(. != ""))), database: $counts[0],
    release: ($release | split("\n") | map(select(startswith("LEASE_IMAGE_"))))}' | put manifest.json.age

# Only now is the set complete: the next run builds on it. The chain first: stopped in between,
# the next run sends some files again. The other way round it would leave them out of its chain.
mv "$work/chain" "$LEASE_STATE_DIR/chain"
mv "$work/now" "$LEASE_STATE_DIR/store.saved"
stamp last-success
[ "$kind" != full ] || stamp last-full
say "backup $set_id is complete ($(($(date -u +%s) - started)) s)"
