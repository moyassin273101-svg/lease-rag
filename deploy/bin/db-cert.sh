#!/usr/bin/env bash
# The database's certificate for the name "db" and the private authority that signs it, in
# memory. Made when missing (after each boot) or within 30 days of its end. The authority's key
# is deleted at once: nobody can make a second certificate the application would accept.
. "$(dirname "$0")/lib.sh"
dir="$LEASE_DB_TLS_DIR"
if [ -s "$dir/ca.crt" ] && [ -s "$dir/server.key" ] &&
  openssl verify -CAfile "$dir/ca.crt" "$dir/server.crt" > /dev/null 2>&1 &&
  openssl x509 -in "$dir/server.crt" -noout -checkend $((30 * 86400)) > /dev/null; then
  exit 0
fi
install -d -m 0755 "$dir"
[ "$(stat --file-system --format=%T "$dir")" = tmpfs ] || die "$dir is not in memory"
work="$(mktemp -d "$dir/.new-XXXXXX")"
trap 'rm -rf "$work"' EXIT
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 397 \
  -subj "/CN=lease-rag database authority" -keyout "$work/ca.key" -out "$work/ca.crt" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign" 2> /dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=db" \
  -keyout "$work/server.key" -out "$work/server.csr" 2> /dev/null
openssl x509 -req -in "$work/server.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" -days 397 \
  -extfile <(printf 'subjectAltName=DNS:db\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n') \
  -out "$work/server.crt" 2> /dev/null
rm -f "$work/ca.key"
chmod 0444 "$work/ca.crt" "$work/server.crt"
chmod 0400 "$work/server.key"
mv -f "$work/ca.crt" "$work/server.crt" "$work/server.key" "$dir/"
say "a new database certificate was made: every service is recreated at the next start"
touch "$dir/changed"
