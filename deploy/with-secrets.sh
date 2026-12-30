#!/bin/sh
# Exports every file of /run/secrets as the variable of its name, then becomes the program.
# The values exist in the process only: not in the compose file, not in `docker inspect`, and
# not in the configuration Docker keeps on its disk.
set -eu
for file in /run/secrets/LEASE_*; do
  [ -f "$file" ] || continue
  value=$(cat "$file")
  [ -n "$value" ] || { echo "the secret ${file##*/} is empty" >&2; exit 1; }
  export "${file##*/}=$value"
done
exec "$@"
