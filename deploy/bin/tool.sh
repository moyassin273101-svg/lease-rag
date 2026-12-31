#!/usr/bin/env bash
# Runs one of the tools (profile "tools") by hand:
#   tool.sh bootstrap administrator --email ... --display-name ...
#   tool.sh purge        tool.sh backfill-embeddings
. "$(dirname "$0")/lib.sh"
case "${1:-}" in
  bootstrap | purge | backfill-embeddings) ;;
  *) die "usage: tool.sh bootstrap|purge|backfill-embeddings [arguments]" ;;
esac
compose run --rm "$@"
