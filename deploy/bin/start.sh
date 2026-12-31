#!/usr/bin/env bash
# Starts the application: settings, secrets, database, migrations, services. Safe to repeat.
#   start.sh                normal start; reads the secrets when they are not in memory
#   start.sh --database     the database only (before a restore on a new machine)
. "$(dirname "$0")/lib.sh"
only_one 600
"$ROOT/deploy/bin/check-config.sh"
while read -r name; do
  [ -s "$LEASE_SECRETS_DIR/$name" ] || { "$ROOT/deploy/bin/fetch-secrets.sh"; break; }
done < <(secret_names)
"$ROOT/deploy/bin/db-cert.sh"
recreate=()
[ ! -e "$LEASE_DB_TLS_DIR/changed" ] || recreate=(--force-recreate)

say "starting the database"
compose up --detach --wait "${recreate[@]}" db
[ "${1:-}" != "--database" ] || { say "the database is ready; nothing else was started"; exit 0; }
[ ! -e "$unfinished" ] || die "a restore of $(cat "$unfinished") has not finished: run restore.sh again"
# A release file put in place by hand must not bring a destructive migration in unseen: only
# release.sh passes an approval on. A new, empty database has nothing to lose.
applied="$(compose exec -T db sh /lease/dump.sh migrations < /dev/null)" || die "the applied migrations could not be read"
if [ -n "$applied" ] && [ -z "${LEASE_DESTRUCTIVE_APPROVED:-}" ]; then
  pending="$(pending_migrations "$(sed -n 's/^LEASE_IMAGE_API=//p' "$RELEASE")")" || die "the migrations could not be compared"
  ! grep '\.destructive\.sql$' <<< "$pending" >&2 || die "a destructive migration goes through release.sh, with an approval"
fi
say "applying the migrations of this release"
compose run --rm -T migrate
say "starting the services"
compose up --detach --remove-orphans "${recreate[@]}"
wait_ready 420 || die "a service is not healthy (deploy/bin/compose.sh logs <service>)"
rm -f "$LEASE_DB_TLS_DIR/changed"
say "started"
