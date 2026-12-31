#!/usr/bin/env bash
# Moves to another release in the order of docs/design/deployment-plan.md 9.2.
#   release.sh <new release.env> [--destructive-approved "<who, date>"]
#   release.sh --rollback      back to the release file before this one (code only, 9.3)
# This directory must already hold the files of that release (compose.prod.yaml, deploy/).
. "$(dirname "$0")/lib.sh"
previous="$LEASE_ETC/release.previous.env"
unproven="$LEASE_STATE_DIR/release.unproven" # there from a release's start until its checks passed
bin="$ROOT/deploy/bin"
# One release or rollback at a time, from the first line to the last. A lock of its own: backup.sh
# and start.sh, which this script runs, take theirs.
exec 6> "$LEASE_STATE_DIR/release.lock"
flock --nonblock 6 || die "another release is running"

not_half_restored

# Every image of a release file is on this machine, or can be fetched now: nothing is changed
# before that is known.
images_present() {
  local one
  while read -r one; do
    # The local test never fetches the scanner (F-140): a stand-in runs in its place.
    [[ -z "${LEASE_TEST_OVERRIDE:-}" || "$one" != clamav/* ]] || continue
    docker image inspect "$one" > /dev/null 2>&1 || docker pull --quiet "$one" > /dev/null || { say "missing: $one"; return 1; }
  done < <(sed -n 's/^LEASE_IMAGE_[A-Z]*=//p' "$1" | sort -u)
}

if [ "${1:-}" = "--rollback" ]; then
  [ -s "$previous" ] || die "there is no previous release file"
  images_present "$previous" || die "nothing was changed"
  cp "$RELEASE" "$RELEASE.swap"; mv "$previous" "$RELEASE"; mv "$RELEASE.swap" "$previous"
  "$bin/check-config.sh"
  compose up --detach
  wait_ready 420 || die "a service is not healthy"
  rm -f "$unproven"
  say "rolled back. The database keeps its new migrations; a destructive one needs the backup"
  exit 0
fi

new="${1:?usage: release.sh <new release.env> | --rollback}"
[ -s "$new" ] || die "$new is missing"
approval=""
[ "${2:-}" != "--destructive-approved" ] || approval="${3:?who approved, and when}"

image="$(sed -n 's/^LEASE_IMAGE_API=//p' "$new")"
[[ "$image" =~ @sha256:[0-9a-f]{64}$ ]] || die "the release file does not name the API image by digest"
images_present "$new" || die "nothing was changed"
pending="$(pending_migrations "$image")" || die "the migrations could not be compared"
say "new migrations: $(printf '%s' "$pending" | tr '\n' ' ')"
if grep -q '\.destructive\.sql$' <<< "$pending"; then
  [ -n "$approval" ] || die "a destructive migration needs the lead's approval for THIS deployment"
  printf '%s destructive migration approved: %s: %s\n' "$(date -u +%FT%TZ)" "$approval" \
    "$(tr '\n' ' ' <<< "$pending")" >> "$LEASE_STATE_DIR/approvals.log"
fi

say "backup before the release"
"$bin/backup.sh"
cp "$RELEASE" "$previous.new"
candidate="$(mktemp "$LEASE_ETC/.release-XXXXXX")"
cp "$new" "$candidate"; chmod 0644 "$candidate"
mv "$candidate" "$RELEASE"
back() { cp "$previous.new" "$RELEASE"; die "$*; the old release file is in place again"; }
"$bin/check-config.sh" || back "the new release file is not accepted"
# Only a release that passed its checks is one to go back to: after one that failed, the file
# from before it stays, also when the same or another release is tried next.
if [ -s "$previous" ] && [ -e "$unproven" ]; then rm -f "$previous.new"
else mv "$previous.new" "$previous"; fi
touch "$unproven"
say "stopping ingestion"
compose stop mover loader stage-a0 stage-a1 stage-a2
LEASE_DESTRUCTIVE_APPROVED="$approval" "$bin/start.sh"
"$bin/verify.sh" --quick
rm -f "$unproven"
say "released. By hand now: a login, one synthetic question, one page picture"
