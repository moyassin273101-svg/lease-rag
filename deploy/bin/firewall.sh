#!/usr/bin/env bash
# The host's own firewall for the containers (docs/design/deployment-plan.md 6.3, point 5).
# Docker's networks are the first layer, Oracle's network rules the outer one. Repeatable: it
# replaces its own two chains and touches no other rule.
#   firewall.sh            apply        firewall.sh --remove   take them away
#
# lr-egress (model gateway): new connections to TCP 443 and to the one name server, nothing else.
#   So not the machine's identity service at 169.254.169.254:80, which gives out its rights.
# lr-edge (proxy): answers to connections from outside only; it opens none itself.
# Every other network of the application is internal: nothing is forwarded for it.
set -euo pipefail
LEASE_ETC="${LEASE_ETC:-/etc/lease-rag}"
resolver="${LEASE_GATEWAY_RESOLVER:-$(sed -n 's/^LEASE_GATEWAY_RESOLVER=//p' "$LEASE_ETC/settings.env")}"
[[ "$resolver" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { echo "no name server in the settings" >&2; exit 1; }
rule() { iptables --wait 10 "$@"; }

for pair in "DOCKER-USER LEASE-FORWARD" "INPUT LEASE-INPUT"; do
  read -r parent chain <<< "$pair"
  while rule -D "$parent" -j "$chain" 2> /dev/null; do :; done
  rule -F "$chain" 2> /dev/null || true
  rule -X "$chain" 2> /dev/null || true
done
[ "${1:-}" != "--remove" ] || exit 0

rule -N DOCKER-USER 2> /dev/null || true
rule -N LEASE-FORWARD
rule -A LEASE-FORWARD -i lr-egress -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
rule -A LEASE-FORWARD -i lr-egress -d "$resolver" -p udp --dport 53 -j RETURN
rule -A LEASE-FORWARD -i lr-egress -d "$resolver" -p tcp --dport 53 -j RETURN
rule -A LEASE-FORWARD -i lr-egress -d 169.254.0.0/16 -j DROP
rule -A LEASE-FORWARD -i lr-egress -p tcp --dport 443 -j RETURN
rule -A LEASE-FORWARD -i lr-egress -j DROP
rule -A LEASE-FORWARD -i lr-edge -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
rule -A LEASE-FORWARD -i lr-edge -j DROP
rule -I DOCKER-USER 1 -j LEASE-FORWARD

# From a container to the host itself: nothing (a published port does not pass INPUT).
rule -N LEASE-INPUT
for bridge in lr-egress lr-edge; do
  rule -A LEASE-INPUT -i "$bridge" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  rule -A LEASE-INPUT -i "$bridge" -j DROP
done
rule -I INPUT 1 -j LEASE-INPUT
echo "firewall rules of the application are in place"
