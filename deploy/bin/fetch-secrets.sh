#!/usr/bin/env bash
# Reads every secret of deploy/secrets.list from the vault with the machine's own identity
# (instance principal: no stored key) into a directory in memory. Prints names, never a value.
#   fetch-secrets.sh           all of them, or none: the old files stay when one fails
#   fetch-secrets.sh --check   lists the names that can be read, writes nothing
. "$(dirname "$0")/lib.sh"
read_secret() {
  timeout 60 oci secrets secret-bundle get-secret-bundle-by-name \
    --auth instance_principal --region "$LEASE_OCI_REGION" \
    --vault-id "$LEASE_OCI_VAULT_ID" --secret-name "$1" \
    --query 'data."secret-bundle-content".content' --raw-output 2> /dev/null | base64 --decode 2> /dev/null
}
acceptable() { # kind, file
  [ -s "$2" ] || return 1
  case "$1" in
    password) [ "$(grep -c '' "$2")" -eq 1 ] && LC_ALL=C grep -Eqx '[]!#-&(-[^-~]{32,128}' "$2" ;;
    key) [ "$(grep -c '' "$2")" -eq 1 ] && LC_ALL=C grep -Eqx '[!-~]{8,}' "$2" ;;
    pem) openssl pkey -in "$2" -noout 2> /dev/null ;;
    *) return 1 ;;
  esac
}

if [ "${1:-}" = "--check" ]; then
  missing=0
  while read -r name; do
    if [ "$(read_secret "$name" | wc -c)" -gt 0 ]; then echo "readable  $name"
    else echo "MISSING   $name"; missing=1; fi
  done < <(secret_names)
  exit "$missing"
fi

install -d -m 0711 "$(dirname "$LEASE_SECRETS_DIR")"
install -d -m 0711 "$LEASE_SECRETS_DIR"
kind="$(stat --file-system --format=%T "$LEASE_SECRETS_DIR")"
[ "$kind" = tmpfs ] || die "$LEASE_SECRETS_DIR is on $kind, not in memory: nothing was written"
staging="$(mktemp -d "$LEASE_SECRETS_DIR/.new-XXXXXX")"
trap 'rm -rf "$staging"' EXIT
while read -r name type; do
  read_secret "$name" > "$staging/$name" || die "the vault did not give $name"
  acceptable "$type" "$staging/$name" || die "$name does not have the form of deploy/secrets.list ($type)"
  chmod 0400 "$staging/$name"
  # User 10001 of the images; the database container starts as root.
  chown 10001:10001 "$staging/$name"
done < <(awk '!/^#/ && NF == 2' "$ROOT/deploy/secrets.list")
[ -z "$(cd "$staging" && sha256sum LEASE_* | awk '{ print $1 }' | sort | uniq -d)" ] ||
  die "two secrets have the same value"
mv -f "$staging"/LEASE_* "$LEASE_SECRETS_DIR/"
say "$(secret_names | wc -l) secrets are in memory"
