#!/usr/bin/env bash
# Compares the running database and store with the numbers of a manifest: row counts, policies,
# functions, migrations, forced row-level security, and EVERY registered PDF by its hash.
#   compare.sh <file with the manifest's "database" object>
. "$(dirname "$0")/lib.sh"
expected="$(jq -S . "${1:?file}")"
actual="$(compose exec -T db sh /lease/dump.sh check | jq -S .)"
failed=0
if [ "$expected" = "$actual" ]; then say "pass: rows, policies, functions and migrations are as recorded"
else
  failed=1; say "FAIL: the database is not as recorded"
  diff <(echo "$expected") <(echo "$actual") >&2 || true
fi
[ "$(jq .without_forced_rls <<< "$actual")" = 0 ] || { failed=1; say "FAIL: a table is without forced row-level security"; }
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
compose exec -T db sh /lease/dump.sh hashes | LC_ALL=C sort > "$work/registered"
compose run --rm -T store-tool hashes < /dev/null | LC_ALL=C sort > "$work/stored"
missing="$(LC_ALL=C comm -23 "$work/registered" "$work/stored" | wc -l)"
if [ "$missing" -eq 0 ]; then say "pass: all $(wc -l < "$work/registered") registered PDFs are in the store with their hash"
else failed=1; say "FAIL: $missing of $(wc -l < "$work/registered") registered PDFs are missing or different"; fi
exit "$failed"
