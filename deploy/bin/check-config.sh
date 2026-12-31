#!/usr/bin/env bash
# Checks the settings and the release file before anything starts. Prints names, never a secret.
. "$(dirname "$0")/lib.sh"
problems=0
bad() { say "settings: $*"; problems=$((problems + 1)); }

[ -r "$RELEASE" ] || die "$RELEASE is missing (made by build-images.sh or the release job)"
for file in "$SETTINGS" "$RELEASE"; do
  [ -z "$(find "$file" -perm /022)" ] || bad "$file can be changed by others than its owner"
done
! grep -Eq '^[A-Z_]+="?<' "$SETTINGS" || bad "a <...> of the example is not filled in"
! grep -Eq '^(LEASE_DB_[A-Z]+_PASSWORD|LEASE_AUTH_HMAC_KEY|LEASE_EMBEDDER_KEY|LEASE_LLM_API_KEY|LEASE_TLS_KEY)=' \
  "$SETTINGS" "$RELEASE" || bad "a secret stands in a file: it belongs in the vault"

case "${LEASE_ACCESS_OPTION:-}" in
  vpn) [ "${LEASE_BIND_ADDRESS:-}" != 0.0.0.0 ] || bad "option vpn binds the VM's private address, not 0.0.0.0" ;;
  allow-list)
    for source in ${LEASE_ALLOWED_SOURCES:-}; do
      [[ "$source" == */32 ]] || bad "option allow-list takes single addresses (/32) only"
    done ;;
  *) bad "LEASE_ACCESS_OPTION is vpn or allow-list" ;;
esac
ipv4='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
[[ "${LEASE_BIND_ADDRESS:-}" =~ $ipv4 ]] || bad "LEASE_BIND_ADDRESS is one IPv4 address"
[[ "${LEASE_GATEWAY_RESOLVER:-}" =~ $ipv4 ]] || bad "LEASE_GATEWAY_RESOLVER is one IPv4 address"
[[ "${LEASE_MODEL_PATH:-}" == /* ]] || bad "LEASE_MODEL_PATH starts with /"
[[ "${LEASE_MODEL_HOST:-}" =~ ^[a-z0-9.-]+\.[a-z]+$ ]] || bad "LEASE_MODEL_HOST is a host name only"
suffix=""; [ "${LEASE_HTTPS_PORT:-443}" = 443 ] || suffix=":$LEASE_HTTPS_PORT"
[ "${LEASE_ORIGIN:-}" = "https://${LEASE_HOST_NAME:-}$suffix" ] || bad "LEASE_ORIGIN is not https:// and LEASE_HOST_NAME"
[ -s "${LEASE_TLS_CERT_FILE:-/nonexistent}" ] || bad "the certificate file is missing"

# Every image by digest: a tag can be moved to another image after it was tested.
for name in API INGEST EMBEDDER PROXY DB CLAMAV; do
  variable="LEASE_IMAGE_$name"
  value="$(sed -n "s/^$variable=//p" "$RELEASE" | tail -n 1)"
  [[ "$value" =~ ^[^[:space:]@]+@sha256:[0-9a-f]{64}$ ]] || bad "$variable is not name@sha256:<digest>"
  # Docker Compose prefers a variable of the environment to the release file.
  [ -z "${!variable+x}" ] || [ "${!variable}" = "$value" ] || bad "$variable in the environment is not the one of the release file"
done
if [ -n "${LEASE_TEST_OVERRIDE:-}" ]; then
  say "WARNING: a TEST override is in use; this is not a production start"
fi
[ "$problems" -eq 0 ] || die "$problems problem(s) in the settings"
compose config --quiet || die "the compose file does not accept these settings"
say "settings and release file are complete"
