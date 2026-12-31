#!/usr/bin/env bash
# Fetches every image of a release file by its digest and shows that it is there. Run on the
# machine after "docker login" (runbook, "Images"). Changes nothing that runs.
#   fetch-images.sh <release.env>
set -euo pipefail
file="${1:?release.env}"
failed=0 count=0
while IFS='=' read -r name image; do
  count=$((count + 1))
  if [[ ! "$image" =~ @sha256:[0-9a-f]{64}$ ]]; then echo "NO DIGEST $name"; failed=1; continue; fi
  # The local test runs with a stand-in scanner and must never download the real one.
  if [[ -n "${LEASE_TEST_OVERRIDE:-}" && "$image" == clamav/* ]]; then echo "skipped   $name (test)"; continue; fi
  docker image inspect "$image" > /dev/null 2>&1 || docker pull --quiet "$image" > /dev/null || true
  if docker image inspect "$image" > /dev/null 2>&1; then echo "present   $name ${image: -64:12}"
  else echo "MISSING   $name"; failed=1; fi
done < <(grep '^LEASE_IMAGE_' "$file")
[ "$count" = 6 ] || { echo "the file does not name six images" >&2; exit 1; }
exit "$failed"
