#!/bin/sh
# The original PDFs (<sha256>.pdf, written once and never changed). Runs in "store-tool".
#   list            the names, one a line
#   pack            the files named on standard input, as a tar on standard output
#   unpack          the files of a tar on standard input, into the store; a file that is there stays
#   unpack-again    the same, and a file that is there is written again (a restore that was cut off
#                   can have left half a file)
#   hashes          "<sha256 of the content>  <name>" of every file
set -eu
cd /store
# An empty store gives no name; a store that cannot be read is an error, never an empty list.
names() {
  found="$(find . -maxdepth 1 -type f -name '*.pdf')" || { echo "the store cannot be read" >&2; return 1; }
  printf '%s\n' "$found" | sed 's|^\./||' | { grep -Ex '[0-9a-f]{64}\.pdf' || [ $? = 1 ]; } | LC_ALL=C sort
}
case "${1:-list}" in
  list) names ;;
  pack) tar --create --file=- --no-recursion --verbatim-files-from --files-from=- ;;
  unpack) tar --extract --file=- --no-same-owner --skip-old-files ;;
  unpack-again) tar --extract --file=- --no-same-owner --unlink-first ;;
  hashes)
    list="$(names)"
    printf '%s' "$list" | xargs -r sha256sum ;;
  *) echo "usage: store.sh list|pack|unpack|unpack-again|hashes" >&2; exit 2 ;;
esac
