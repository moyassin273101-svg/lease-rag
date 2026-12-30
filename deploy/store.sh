#!/bin/sh
# The original PDFs (<sha256>.pdf, written once and never changed). Runs in "store-tool".
#   list            the names, one a line
#   pack            the files named on standard input, as a tar on standard output
#   unpack          the files of a tar on standard input, into the store; a file that is there stays
#   hashes          "<sha256 of the content>  <name>" of every file
set -eu
cd /store
names() { find . -maxdepth 1 -type f -name '*.pdf' | sed 's|^\./||' | grep -Ex '[0-9a-f]{64}\.pdf' | LC_ALL=C sort || true; }
case "${1:-list}" in
  list) names ;;
  pack) tar --create --file=- --no-recursion --verbatim-files-from --files-from=- ;;
  unpack) tar --extract --file=- --no-same-owner --skip-old-files ;;
  hashes) names | xargs -r sha256sum ;;
  *) echo "usage: store.sh list|pack|unpack|hashes" >&2; exit 2 ;;
esac
