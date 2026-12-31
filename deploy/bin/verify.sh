#!/usr/bin/env bash
# The checks of docs/design/deployment-plan.md section 15 that the machine can make itself. Each
# line says pass, FAIL, or "by hand". A line that was not run is not a pass.
#   verify.sh           all        verify.sh --quick    after a release
. "$(dirname "$0")/lib.sh"
failed=0
check() { # name, command...
  local name="$1"; shift
  if "$@" > /dev/null 2>&1; then echo "pass     $name"; else echo "FAIL     $name"; failed=$((failed + 1)); fi
}
refuse() { ! "$@"; }
hand() { echo "by hand  $*"; }
address="$LEASE_BIND_ADDRESS"; [ "$address" != 0.0.0.0 ] || address=127.0.0.1
port="${LEASE_HTTPS_PORT:-443}"
base="https://$LEASE_HOST_NAME:$port"
web() { curl --silent --max-time 15 --cacert "$LEASE_TLS_CERT_FILE" --resolve "$LEASE_HOST_NAME:$port:$address" "$@"; }
code() { local want="$1"; shift; [ "$(web --output /dev/null --write-out '%{http_code}' "$@")" = "$want" ]; }
header() { web --head "$base$1" | tr -d '\r' | grep -iqE "$2"; }
inside() { local service="$1"; shift; compose exec -T "$service" "$@" < /dev/null; }
# From a container: can it open a connection there? (Python is in every image of ours.)
connects() { inside "$1" python -c "import socket,sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 4)" "$2" "$3"; }
resolves() { inside "$1" python -c "import socket,sys; socket.getaddrinfo(sys.argv[1], 443)" "$2"; }

[ -z "${LEASE_TEST_OVERRIDE:-}" ] || { echo "FAIL     a TEST override is in use (the scanner is not the real one)"; failed=1; }

check "the application is ready, through the proxy" code 200 "$base/api/health/ready"
check "every service runs" test -z "$(compose ps --all --format '{{.Service}} {{.State}}' | grep -v ' running$')"
check "the page loads" code 200 "$base/"
running_images() {
  local id
  for id in $(compose ps --quiet); do docker inspect --format '{{.Config.Image}}' "$id"; done | sort -u
}
images_match() { [ -z "$(comm -23 <(running_images) <(sed -n 's/^LEASE_IMAGE_[A-Z]*=//p' "$RELEASE" | sort -u))" ]; }
check "running images are those of the release file" images_match
[ "${1:-}" != "--quick" ] || exit "$((failed > 0))"

# --- development login, cookies, origin
check "the development login is absent" code 404 -X POST -H "Origin: $LEASE_ORIGIN" -H 'Content-Type: application/json' -d '{}' "$base/api/auth/dev-login"
check "a POST from another origin is refused" code 403 -X POST -H 'Origin: https://other.example' -H 'Content-Type: application/json' -d '{"username":"nobody","password":"none"}' "$base/api/auth/login"
check "without a session: 401" code 401 "$base/api/me"
check "the API description is off" code 404 "$base/api/openapi.json"
dev_auth_refused() {
  compose run --rm -T --no-deps -e LEASE_DEV_AUTH=true api python -c '
from pydantic import ValidationError
from lease_rag.config import Settings
try:
    Settings()
except ValidationError as error:
    raise SystemExit(0 if "dev_auth" in str(error) else 1)
raise SystemExit(1)' < /dev/null
}
check "the API refuses to start with the development login" dev_auth_refused
hand "session cookie: Secure, HttpOnly, SameSite=Strict, path /api (look at it after a login)"

# --- TLS and headers
tls() { openssl s_client -connect "$address:$port" -servername "$LEASE_HOST_NAME" "$@" < /dev/null 2> /dev/null | grep -Eq '^ *(New, TLS|Protocol *: TLS|Protocol: TLS)v1\.[23]'; }
check "TLS 1.2 answers" tls -tls1_2
check "TLS 1.3 answers" tls -tls1_3
check "TLS 1.1 does not answer" refuse openssl s_client -connect "$address:$port" -servername "$LEASE_HOST_NAME" -tls1_1 -cipher 'ALL:@SECLEVEL=0' < /dev/null
check "another host name gets no answer" refuse curl -sk --max-time 5 --resolve "other.example:$port:$address" "https://other.example:$port/"
check "the certificate matches the name" openssl x509 -in "$LEASE_TLS_CERT_FILE" -noout -checkhost "$LEASE_HOST_NAME" -checkend $((21 * 86400))
check "Content-Security-Policy on the page" header / "^content-security-policy: default-src 'self'; img-src 'self' blob:;"
check "no content sniffing, no referrer" header / '^referrer-policy: no-referrer'
if [ "${LEASE_HSTS_ENABLED:-false}" = true ]; then
  check "HSTS" header / '^strict-transport-security: max-age='
else
  hand "HSTS is off: switch it on after one certificate renewal"
fi

# --- nothing else is reachable
published() { docker ps --filter "label=com.docker.compose.project=${LEASE_PROJECT:-lease-rag-prod}" --format '{{.Names}} {{.Ports}}' | grep -- '->' | grep -v -- '-proxy-'; }
check "only the proxy publishes a port" refuse published
hand "from a phone on mobile data: 443, 22 and 5432 do not answer"

# --- database TLS
plain() { inside api python -c "
import asyncio, asyncpg, os
asyncio.run(asyncpg.connect(host='db', user='lease_app', password=open('/run/secrets/LEASE_DB_APP_PASSWORD').read().strip(), database=os.environ['LEASE_DB_NAME'], ssl='$1', timeout=5))"; }
check "the database accepts the API's verified connection" plain verify-full
check "the database refuses a connection without TLS" refuse plain disable
without_ca() { inside api python -c "
import asyncio, asyncpg, os, ssl
asyncio.run(asyncpg.connect(host='db', user='lease_app', password=open('/run/secrets/LEASE_DB_APP_PASSWORD').read().strip(), database=os.environ['LEASE_DB_NAME'], ssl=ssl.create_default_context(), timeout=5))"; }
check "a client without the authority's certificate does not connect" refuse without_ca

# --- the way out
model_tls() { inside api python -c "
import socket, ssl, sys
ssl.create_default_context().wrap_socket(socket.create_connection((sys.argv[1], 443), 8), server_hostname=sys.argv[2]).close()" "$1" "$2"; }
if [ -z "${LEASE_NO_INTERNET_CHECK:-}" ]; then
  check "the API reaches the model host, certificate checked" model_tls "$LEASE_MODEL_HOST" "$LEASE_MODEL_HOST"
fi
check "the gateway refuses any other name" refuse model_tls "$LEASE_MODEL_HOST" example.com
# The controls: the same probes do succeed where a way exists, so a refusal below means something.
for pair in "api db 5432" "worker db 5432" "loader db 5432" "mover clamd 3310" "embedder 127.0.0.1 8090"; do
  # shellcheck disable=SC2086
  check "control: the probe works in ${pair%% *}" connects $pair
done
check "control: a name of the application resolves" resolves api db
for service in api worker loader embedder mover; do
  check "$service opens no connection to the internet" refuse connects "$service" 1.1.1.1 443
  check "$service does not reach the machine's identity service" refuse connects "$service" 169.254.169.254 80
  check "$service resolves no outside name" refuse resolves "$service" example.com
done
check "the API reaches the gateway on 443 only" refuse connects api "$LEASE_MODEL_HOST" 80
export SETTINGS RELEASE # for the shell that "timeout" starts
check "control: that shell reaches the database's container" timeout 20 bash -c "$(declare -f inside compose); inside db true"
db_out() { inside db bash -c 'exec 3<>/dev/tcp/1.1.1.1/443'; }
check "the database opens no connection to the internet" refuse timeout 8 bash -c "$(declare -f db_out inside compose); db_out"
hand "DNS: capture port 53 on the host during a lookup in each container (runbook, step 11)"

# --- secrets and logs
marker="probe$(date +%s)"
web --output /dev/null "$base/api/contracts?q=$marker" || true
web --output /dev/null "$base/?q=$marker" || true
sleep 1
# What is searched must have been read: no answer and an empty one are not a pass.
no_marker() { local text; text="$(compose logs --no-color --since 2m 2>&1)" && [ -n "$text" ] && ! grep -q "$marker" <<< "$text"; }
check "no query string in any log" no_marker
secret_values() { # is any secret's value in the text on standard input?
  local text name; text="$(cat)"
  while read -r name; do
    [ "$name" != LEASE_TLS_KEY ] || continue
    ! grep -qF -- "$(cat "$LEASE_SECRETS_DIR/$name")" <<< "$text" || return 0
  done < <(secret_names)
  return 1
}
inspected() { local ids; ids="$(compose ps --all --quiet)" && [ -n "$ids" ] && xargs docker inspect <<< "$ids"; }
every_log() { compose logs --no-color 2>&1; }
no_secret_in() { local text; text="$("$1")" && [ -n "$text" ] && [ -n "$(secret_names)" ] && ! secret_values <<< "$text"; }
check "no secret in docker inspect" no_secret_in inspected
check "no secret in any log" no_secret_in every_log
in_memory() { [ "$(stat --file-system --format=%T "$LEASE_SECRETS_DIR")" = tmpfs ]; }
check "the secrets are in memory" in_memory
check "no swap (memory is not written to the disk)" test -z "$(tail -n +2 /proc/swaps)"
hand "a second machine cannot read the vault; Bastion opens from the lead's address only"
hand "streaming, client address, limits under load, rollback, encryption at rest: runbook step 11"
hand "Backups, Restore and Alarms: after runbook steps 12 and 13"
echo
[ "$failed" = 0 ] || { echo "$failed check(s) FAILED"; exit 1; }
echo "no check failed; the lines 'by hand' are still to do"
