#!/bin/sh
# Renders the configuration of one role into /tmp (the file system is read-only) and starts
# nginx in the foreground. Every value is checked first: a value goes into a configuration
# file, so a wrong one stops the container instead of changing what the file means.
set -eu

role="${1:-proxy}"
out=/tmp/nginx.conf

refuse() {
  echo "$role not started: $1" >&2
  exit 1
}

host_name() {
  printf '%s' "$2" | grep -Eqx '[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+' ||
    refuse "$1 is not a host name in small letters"
}

case "$role" in
  proxy)
    host_name LEASE_HOST_NAME "${LEASE_HOST_NAME:-}"
    # Who may connect (option A: the office's internal range; option C: its public address).
    # Never empty and never the whole internet: at least a /8.
    allow=""
    for source in ${LEASE_ALLOWED_SOURCES:-}; do
      printf '%s' "$source" | grep -Eqx '([0-9]{1,3}\.){3}[0-9]{1,3}/([89]|[12][0-9]|3[0-2])' ||
        refuse "LEASE_ALLOWED_SOURCES holds something that is not an IPv4 range from /8 to /32"
      allow="${allow}allow ${source}; "
    done
    [ -n "$allow" ] || refuse "LEASE_ALLOWED_SOURCES is empty"
    export LEASE_ALLOW_LINES="$allow"
    LEASE_HSTS_VALUE=""
    [ "${LEASE_HSTS_ENABLED:-false}" = "true" ] && LEASE_HSTS_VALUE="max-age=31536000; includeSubDomains"
    export LEASE_HSTS_VALUE
    [ -r /run/secrets/LEASE_TLS_KEY ] || refuse "the TLS key cannot be read"
    # shellcheck disable=SC2016  # names for envsubst, not values
    envsubst '$LEASE_HOST_NAME $LEASE_ALLOW_LINES $LEASE_HSTS_VALUE' \
      < /lease/proxy.conf.template > "$out"
    ;;
  gateway)
    host_name LEASE_MODEL_HOST "${LEASE_MODEL_HOST:-}"
    printf '%s' "${LEASE_GATEWAY_RESOLVER:-}" | grep -Eqx '([0-9]{1,3}\.){3}[0-9]{1,3}' ||
      refuse "LEASE_GATEWAY_RESOLVER is not an IPv4 address"
    # shellcheck disable=SC2016
    envsubst '$LEASE_MODEL_HOST $LEASE_GATEWAY_RESOLVER' < /lease/gateway.conf.template > "$out"
    ;;
  *) refuse "unknown role" ;;
esac

# An nginx error line quotes the request line, the upstream address and the referrer, each with
# its query string (search text, F-60). Everything from ", request: " on is cut before the line
# reaches the log; the access log has the path, the status and the request ID.
rm -f /tmp/error.fifo
mkfifo -m 0600 /tmp/error.fifo
awk '{ sub(/, request: .*/, ""); print; fflush() }' < /tmp/error.fifo >&2 &

exec nginx -c "$out" -g 'daemon off;'
