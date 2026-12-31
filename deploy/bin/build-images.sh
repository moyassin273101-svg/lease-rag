#!/usr/bin/env bash
# Builds the four images of a release on the lead's workstation and writes its release file,
# every image by digest (runbook, "Images"). No GitHub job does this yet (Architect, 2026-12-31).
#   build-images.sh <registry/prefix> <version> <release.env to write>           the local test
#       (only where Docker gives a built image a digest without a push: its containerd image store)
#   build-images.sh <registry/prefix> <version> <release.env to write> --push    a real release
#   build-images.sh --check <release.env>      asks the registry: does it hold these digests?
# --push needs "docker login" before it; this script never sees the token.
set -euo pipefail
cd "$(dirname "$0")/../.."

# The digest the REGISTRY gives for each image of the file, not the one this machine remembers.
check() {
  local name wanted got failed=0
  [ "$(grep -cE '^LEASE_IMAGE_(API|INGEST|EMBEDDER|PROXY)=[^ ]+@sha256:[0-9a-f]{64}$' "$1")" = 4 ] ||
    { echo "$1 does not name the four images by digest" >&2; return 1; }
  while IFS='=' read -r name wanted; do
    got="$(docker buildx imagetools inspect "$wanted" --format '{{.Manifest.Digest}}' 2> /dev/null || true)"
    if [ "$got" = "${wanted##*@}" ]; then echo "same      $name ${got:7:12}"
    else echo "DIFFERENT $name (registry: ${got:-no answer})"; failed=1; fi
  done < <(grep -E '^LEASE_IMAGE_(API|INGEST|EMBEDDER|PROXY)=' "$1")
  return "$failed"
}
if [ "${1:-}" = "--check" ]; then check "${2:?release.env}"; exit; fi

prefix="${1:?registry/prefix}"; version="${2:?version}"; out="${3:?file}"; push="${4:-}"
[ -d frontend/dist ] || { echo "build the frontend first: (cd frontend && npm ci && npm run build)" >&2; exit 1; }
if [ "$push" = "--push" ] && [ -n "$(git status --porcelain)" ]; then
  echo "there are changes that are not committed: a release is built from a commit" >&2; exit 1
fi
build() { docker build --quiet --platform linux/amd64 --file "$2" --tag "$prefix-$1:$version" . > /dev/null; }
build api Dockerfile & a=$!
build ingest Dockerfile.ingest & b=$!
build embedder Dockerfile.embedder & c=$!
build proxy deploy/proxy/Dockerfile & d=$!
for job in "$a" "$b" "$c" "$d"; do wait "$job"; done
if [ "$push" = "--push" ]; then
  for one in api ingest embedder proxy; do docker push --quiet "$prefix-$one:$version" > /dev/null; done
fi
# The entry of THIS repository: an image can carry digests of several.
digest() {
  docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$prefix-$1:$version" |
    grep -F "$prefix-$1@" | head -n 1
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
} > "$out.new" || true
[ "$(grep -cE '@sha256:[0-9a-f]{64}$' "$out.new")" = 6 ] ||
  { rm -f "$out.new"; echo "an image has no digest (without --push Docker needs its containerd image store): $out was not written" >&2; exit 1; }
mv "$out.new" "$out"
[ "$push" != "--push" ] || check "$out" || { echo "the registry does not hold what was built: do not release" >&2; exit 1; }
echo "written: $out"
