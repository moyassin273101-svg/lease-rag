#!/usr/bin/env bash
# LOCAL TEST of the proxy image with a stub API: what the full stack cannot show without a model
# or a fault. Runs on the stand-in host: local.sh run deploy/test/proxy.sh. Takes about 80 s (one
# answer is silent for 70 s, longer than an answer may take).
set -euo pipefail
. "$(dirname "$0")/../bin/lib.sh"
image="${1:-$(sed -n 's/^LEASE_IMAGE_PROXY=//p' "$RELEASE")}"; api="$(sed -n 's/^LEASE_IMAGE_API=//p' "$RELEASE")"
net=lease-proxytest; failed=0
clean() { docker rm --force $net-api $net-proxy > /dev/null 2>&1 || true; docker network rm $net > /dev/null 2>&1 || true; }
clean; trap clean EXIT
docker network create --subnet 10.213.79.0/28 $net > /dev/null
docker run --detach --name $net-api --network $net --network-alias api -v "$ROOT/deploy/test/stub_api.py:/stub.py:ro" "$api" python /stub.py > /dev/null
docker run --detach --name $net-proxy --network $net --ip 10.213.79.10 --read-only --cap-drop ALL \
  --tmpfs /tmp:size=32m,uid=10001,mode=0700 -v "$LEASE_SECRETS_DIR/LEASE_TLS_KEY:/run/secrets/LEASE_TLS_KEY:ro" \
  -v "$LEASE_TLS_CERT_FILE:/etc/lease/tls.crt:ro" -e LEASE_HOST_NAME="$LEASE_HOST_NAME" \
  -e LEASE_ALLOWED_SOURCES="${ALLOW:-10.213.79.0/28}" "$image" proxy > /dev/null
web() { curl --silent --show-error --cacert "$LEASE_TLS_CERT_FILE" --resolve "$LEASE_HOST_NAME:8443:10.213.79.10" "$@"; }
site="https://$LEASE_HOST_NAME:8443"
ok() { if [ "$2" = yes ]; then echo "pass  $1"; else echo "FAIL  $1"; failed=1; fi; }
yes_if() { if "$@" > /dev/null 2>&1; then echo yes; else echo no; fi; }
for _ in $(seq 20); do web -o /dev/null "$site/" 2> /dev/null && break; sleep 0.5; done
web -N "$site/api/chat?gap=70" > "/tmp/long" 2>&1 & long=$!

echoed="$(web -H 'X-Forwarded-For: 203.0.113.9' -H 'Forwarded: for=203.0.113.9' -H 'X-Real-IP: 203.0.113.9' -H 'X-Request-ID: chosen' "$site/api/echo?q=kept")"
own="$(jq -r '.headers["X-Forwarded-For"]' <<< "$echoed")"
ok "a forged client address is replaced ($own)" "$(yes_if test "$own" = 10.213.79.1)"
ok "no other forged header arrives" "$(if grep -q '203.0.113.9\|chosen' <<< "$echoed"; then echo no; else echo yes; fi)"
ok "the /api prefix is taken off, the query is passed on" "$(yes_if test "$(jq -r .path <<< "$echoed")" = '/echo?q=kept')"

# When each piece ARRIVES (sent at 0, 1 and 4 s): a proxy that collects the answer sends the
# headers at once and all pieces together at the end.
between="$(web -N "$site/api/chat?gap=3" | while IFS= read -r line; do case "$line" in *piece*) date +%s.%N ;; esac; done |
  awk 'NR == 1 { first = $1 } { last = $1 } END { printf "%d %.1f", NR, last - first }')"
ok "an answer arrives piece by piece (pieces, seconds from first to last: $between)" "$(awk '{ print ($1 == 3 && $2 > 3) ? "yes" : "no" }' <<< "$between")"

broken="$(web -w ' %{http_code}' "$site/api/broken?q=marker-in-query")"
ok "an API that fails: 503 as JSON" "$(yes_if grep -q '"service_unavailable".* 503$' <<< "$broken")"
logs="$(docker logs $net-proxy 2>&1)"
ok "the failure is in the error log" "$(yes_if grep -q 'upstream prematurely closed' <<< "$logs")"
ok "no query string in the access or error log" "$(if grep -q 'marker-in-query\|kept' <<< "$logs"; then echo no; else echo yes; fi)"

wait "$long" || true
pieces="$(grep -c piece /tmp/long || true)"
ok "an answer with 70 s of silence is not cut ($pieces of 3 pieces)" "$(yes_if test "$pieces" = 3)"
for bad in "" "0.0.0.0/0" "10.0.0.0/8; deny all" "office"; do
  out="$(docker run --rm -e LEASE_HOST_NAME="$LEASE_HOST_NAME" -e LEASE_ALLOWED_SOURCES="$bad" --tmpfs /tmp:uid=10001 "$image" proxy 2>&1 || true)"
  ok "allowed sources '$bad' are refused" "$(yes_if grep -q 'not started' <<< "$out")"
done
docker rm --force $net-proxy > /dev/null
docker run --detach --name $net-proxy --network $net --ip 10.213.79.10 --read-only --cap-drop ALL \
  --tmpfs /tmp:size=32m,uid=10001,mode=0700 -v "$LEASE_SECRETS_DIR/LEASE_TLS_KEY:/run/secrets/LEASE_TLS_KEY:ro" \
  -v "$LEASE_TLS_CERT_FILE:/etc/lease/tls.crt:ro" -e LEASE_HOST_NAME="$LEASE_HOST_NAME" \
  -e LEASE_ALLOWED_SOURCES="198.51.100.7/32" "$image" proxy > /dev/null
sleep 2
ok "an address that is not allowed gets 403" "$(yes_if test "$(web -o /dev/null -w '%{http_code}' "$site/")" = 403)"
exit "$failed"
