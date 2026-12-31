#!/usr/bin/env bash
# The host's own firewall for the containers (docs/design/deployment-plan.md 6.3, point 5).
# Docker's networks are the first layer, Oracle's network rules the outer one. Repeatable: it
# replaces its own two chains in ONE step of the kernel and touches no other rule. When that step
# fails, the rules that were there stay in force.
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

if [ "${1:-}" = "--remove" ]; then
  for pair in "DOCKER-USER LEASE-FORWARD" "INPUT LEASE-INPUT"; do
    read -r parent chain <<< "$pair"
    while rule -D "$parent" -j "$chain" 2> /dev/null; do :; done
    rule -F "$chain" 2> /dev/null || true
    rule -X "$chain" 2> /dev/null || true
  done
  exit 0
fi

rule -N DOCKER-USER 2> /dev/null || true
# The jumps come first in their chains. One that is there already is not added again.
jumps=""
for pair in "DOCKER-USER LEASE-FORWARD" "INPUT LEASE-INPUT"; do
  read -r parent chain <<< "$pair"
  [ "$(rule -S "$parent" 1 2> /dev/null)" = "-A $parent -j $chain" ] || jumps+="-I $parent 1 -j $chain"$'\n'
done
# --noflush: other chains stay. A chain named with ":" is emptied and filled again. All or nothing.
# LEASE-INPUT: from a container to the host itself nothing (a published port does not pass INPUT).
iptables-restore --wait 10 --noflush <<RULES
*filter
:LEASE-FORWARD - [0:0]
:LEASE-INPUT - [0:0]
-A LEASE-FORWARD -i lr-egress -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
-A LEASE-FORWARD -i lr-egress -d $resolver -p udp --dport 53 -j RETURN
-A LEASE-FORWARD -i lr-egress -d $resolver -p tcp --dport 53 -j RETURN
-A LEASE-FORWARD -i lr-egress -d 169.254.0.0/16 -j DROP
-A LEASE-FORWARD -i lr-egress -p tcp --dport 443 -j RETURN
-A LEASE-FORWARD -i lr-egress -j DROP
-A LEASE-FORWARD -i lr-edge -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
-A LEASE-FORWARD -i lr-edge -j DROP
-A LEASE-INPUT -i lr-egress -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
-A LEASE-INPUT -i lr-egress -j DROP
-A LEASE-INPUT -i lr-edge -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
-A LEASE-INPUT -i lr-edge -j DROP
${jumps}COMMIT
RULES
echo "firewall rules of the application are in place"
