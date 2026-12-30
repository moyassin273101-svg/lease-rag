#!/usr/bin/env bash
# Builds the four images of a release and writes its release file, every image by digest.
#   build-images.sh <registry/prefix> <version> <release.env to write> [--push]
# Without --push the images stay on this machine (the local test). Where this runs for a real
# release, and how it signs in to the registry, is open (deployment-plan.md 9.1).
set -euo pipefail
prefix="${1:?registry/prefix}"; version="${2:?version}"; out="${3:?file}"; push="${4:-}"
cd "$(dirname "$0")/../.."
[ -d frontend/dist ] || { echo "build the frontend first: (cd frontend && npm ci && npm run build)" >&2; exit 1; }
build() { docker build --quiet --file "$2" --tag "$prefix-$1:$version" . > /dev/null; }
build api Dockerfile & a=$!
build ingest Dockerfile.ingest & b=$!
build embedder Dockerfile.embedder & c=$!
build proxy deploy/proxy/Dockerfile & d=$!
for job in "$a" "$b" "$c" "$d"; do wait "$job"; done
digest() {
  [ "$push" != "--push" ] || docker push --quiet "$prefix-$1:$version" > /dev/null
  docker image inspect --format '{{index .RepoDigests 0}}' "$prefix-$1:$version"
}
pinned() { grep -oE "$1[^ ]*@sha256:[0-9a-f]{64}" compose.yaml | head -n 1; }
{
  echo "# Release $version, $(git rev-parse HEAD 2> /dev/null || echo 'no commit')"
  echo "LEASE_IMAGE_API=$(digest api)"
  echo "LEASE_IMAGE_INGEST=$(digest ingest)"
  echo "LEASE_IMAGE_EMBEDDER=$(digest embedder)"
  echo "LEASE_IMAGE_PROXY=$(digest proxy)"
  echo "LEASE_IMAGE_DB=$(pinned pgvector/pgvector)"
  echo "LEASE_IMAGE_CLAMAV=$(pinned clamav/clamav)"
} > "$out"
[ "$(grep -cE '@sha256:[0-9a-f]{64}$' "$out")" = 6 ] || { echo "an image has no digest" >&2; exit 1; }
