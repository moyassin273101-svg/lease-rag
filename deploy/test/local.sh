#!/usr/bin/env bash
# Runs the deployment package on a development machine (Docker Desktop): synthetic data, random
# secrets, a self-signed certificate, directories in place of Oracle's vault and bucket, and a
# stand-in for the scanner. A project of its own, "lease-rag-prodtest", on
# 127.0.0.1:${LEASE_TEST_PORT:-18443}: what "down" removes can never be the real one's.
#   local.sh setup <release.env>   makes the stand-in host and its files
#   local.sh run <command...>      runs a command on it, in /opt of the stand-in (deploy/bin/...)
#   local.sh sync                  copies this directory to it again
#   local.sh down                  removes the project, its volumes and the stand-in
# The files lie in two Docker volumes, seen by the stand-in under the same path as by the Docker
# daemon, so the paths in the compose file mean the same to both.
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.."
disk=/var/lib/docker/volumes/lease-prodhost-disk/_data
memory=/var/lib/docker/volumes/lease-prodhost-memory/_data
host=lease-prodhost
project=lease-rag-prodtest

sync() {
  git ls-files -z --cached --others --exclude-standard -- compose.prod.yaml deploy docker migrations compose.yaml |
    tar --null --create --file=- --files-from=- |
    docker exec -i "$host" sh -c "mkdir -p $disk/app && tar -xf - -C $disk/app && chmod -R go+rX $disk/app && chmod +x $disk/app/deploy/bin/*.sh"
}
run() {
  local terminal=(); [ ! -t 0 ] || terminal=(-t)
  docker exec -i "${terminal[@]}" -w "$disk/app" "$host" "$@"
}
case "${1:-}" in
  setup)
    release="${2:?release.env}"
    # Never start over something that is there. The real project uses the same network bridges, so
    # the test does not run beside it either.
    for kind in "ps --all" "volume ls" "network ls"; do
      for one in "$project" lease-rag-prod; do
        # shellcheck disable=SC2086  # two words
        [ -z "$(docker $kind --quiet --filter "label=com.docker.compose.project=$one")" ] ||
          { echo "a project $one exists on this machine: nothing was changed" >&2; exit 3; }
      done
    done
    [ -z "$(docker volume ls --quiet --filter name=lease-prodhost)$(docker ps --all --quiet --filter "name=$host")" ] ||
      { echo "a stand-in exists already (local.sh down removes it): nothing was changed" >&2; exit 3; }
    docker volume create lease-prodhost-disk > /dev/null
    docker volume create --opt type=tmpfs --opt device=tmpfs --opt o=size=32m,mode=0711 lease-prodhost-memory > /dev/null
    # "--network host": the published port is on the loopback of the machine Docker runs on.
    docker run --detach --user 0:0 --name "$host" --restart no --network host \
      -v /var/run/docker.sock:/var/run/docker.sock \
      -v "lease-prodhost-disk:$disk" -v "lease-prodhost-memory:$memory" \
      -e LEASE_PROJECT="$project" -e COMPOSE_PROJECT_NAME="$project" \
      -e LEASE_ETC="$disk/etc" -e FAKE_OCI="$disk/oracle" -e LEASE_TEST_OVERRIDE="$disk/app/deploy/test/compose.test.yaml" \
      --init lease-rag-prodhost:local sleep infinity > /dev/null
    sync
    docker exec -i "$host" sh -c "mkdir -p $disk/etc && cat > $disk/etc/release.env && chmod 0644 $disk/etc/release.env && ln -s $disk/etc /etc/lease-rag" < "$release"
    run bash deploy/test/prepare.sh "$disk" "$memory" "${LEASE_TEST_PORT:-18443}" "${LEASE_TEST_MODEL_HOST:-model.synthetic.example}"
    ;;
  sync) sync ;;
  run) shift; run "$@" ;;
  down)
    # Only the test's own project and the stand-in.
    docker volume inspect lease-prodhost-disk > /dev/null 2>&1 ||
      { echo "no local test exists here: nothing was removed" >&2; exit 3; }
    docker ps --all --quiet --filter "label=com.docker.compose.project=$project" | xargs -r docker rm --force > /dev/null
    docker network ls --quiet --filter "label=com.docker.compose.project=$project" | xargs -r docker network rm > /dev/null
    docker volume ls --quiet --filter "label=com.docker.compose.project=$project" | xargs -r docker volume rm > /dev/null
    docker rm --force "$host" > /dev/null 2>&1 || true
    docker volume rm --force lease-prodhost-disk lease-prodhost-memory > /dev/null
    ;;
  *) sed -n '2,15p' "$0"; exit 2 ;;
esac
