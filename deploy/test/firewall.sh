#!/usr/bin/env bash
# LOCAL TEST of deploy/bin/firewall.sh in a network namespace of its own: bridges with the real
# names, one "container" behind each, and an "internet" behind a third link. Needs a container
# with NET_ADMIN and SYS_ADMIN; it changes nothing outside that container:
#   docker run --rm --user 0:0 --network none --cap-add NET_ADMIN --cap-add SYS_ADMIN --sysctl net.ipv4.ip_forward=1 \
#     --security-opt apparmor=unconfined -v "$PWD:/w:ro" lease-rag-prodhost:local bash /w/deploy/test/firewall.sh
set -euo pipefail
bin="$(cd "$(dirname "$0")/../bin" && pwd)"
failed=0
mount -t tmpfs tmpfs /run
[ "$(cat /proc/sys/net/ipv4/ip_forward)" = 1 ] || { echo "start it with --sysctl net.ipv4.ip_forward=1" >&2; exit 1; }
ip link set lo up
node() { # name, link on the host, host address, node address
  ip netns add "$1"
  ip link add "$2" type veth peer name eth0 netns "$1"
  ip addr add "$3/24" dev "$2"; ip link set "$2" up
  ip -n "$1" addr add "$4/24" dev eth0; ip -n "$1" link set eth0 up; ip -n "$1" link set lo up
  ip -n "$1" route add default via "$3"
}
node gateway lr-egress 10.1.1.1 10.1.1.2
node proxy lr-edge 10.1.2.1 10.1.2.2
node world wan 192.0.2.1 192.0.2.2
ip -n world addr add 169.254.169.254/32 dev lo
ip -n world addr add 9.9.9.9/32 dev lo
ip route add 169.254.169.254 via 192.0.2.2; ip route add 9.9.9.9 via 192.0.2.2
serve='import socket,threading,time
kept=[]
for p in (53,80,443,8080):
    s=socket.socket(); s.setsockopt(1,2,1); s.bind(("0.0.0.0",p)); s.listen(50); kept.append(s)
time.sleep(99)'
for space in world proxy; do ip netns exec "$space" python3 -c "$serve" & done
python3 -c "$serve" &
sleep 1
iptables -N DOCKER-USER; iptables -A FORWARD -j DOCKER-USER
connect() { ip netns exec "$1" python3 -c 'import socket,sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 1)' "$2" "$3" 2> /dev/null; }
want() { # yes|no, from, address, port, text
  local got=no; ! connect "$2" "$3" "$4" || got=yes
  if [ "$got" = "$1" ]; then echo "pass  $5: $1"; else echo "FAIL  $5: $got"; failed=1; fi
}
want yes gateway 192.0.2.2 8080 "without the rules, any port is open (control)"
want yes proxy 192.0.2.2 443 "without the rules, the proxy gets out (control)"
export LEASE_GATEWAY_RESOLVER=9.9.9.9
"$bin/firewall.sh"; "$bin/firewall.sh"
want yes gateway 192.0.2.2 443 "gateway to the internet, 443"
want no gateway 192.0.2.2 80 "gateway to the internet, 80"
want no gateway 192.0.2.2 8080 "gateway to the internet, another port"
want yes gateway 9.9.9.9 53 "gateway to the name server, 53"
want no gateway 192.0.2.2 53 "gateway to another name server"
want no gateway 169.254.169.254 80 "gateway to the machine's identity service"
want no gateway 169.254.169.254 443 "gateway to the identity service's address, 443"
want no gateway 10.1.1.1 8080 "gateway to the host itself"
want no gateway 10.1.2.2 8080 "gateway to the proxy"
want no proxy 192.0.2.2 443 "proxy to the internet, 443"
want no proxy 10.1.2.1 443 "proxy to the host itself"
want yes world 10.1.2.2 443 "the outside to the proxy, 443"
[ "$(iptables -S DOCKER-USER | grep -c LEASE-FORWARD)" = 1 ] && echo "pass  applied twice, there once" || failed=1
# A change that fails (the address passes the script's own check, not iptables) changes nothing.
if LEASE_GATEWAY_RESOLVER=999.9.9.9 "$bin/firewall.sh" > /dev/null 2>&1; then echo "FAIL  a wrong address was accepted"; failed=1; fi
want no gateway 192.0.2.2 80 "after a change that failed, 80"
want yes gateway 9.9.9.9 53 "after a change that failed, the name server"
want no proxy 192.0.2.2 443 "after a change that failed, the proxy to the internet"
LEASE_GATEWAY_RESOLVER=169.254.169.254 "$bin/firewall.sh" > /dev/null
want yes gateway 169.254.169.254 53 "with Oracle's name server: 53"
want no gateway 169.254.169.254 80 "with Oracle's name server: its identity service"
"$bin/firewall.sh" --remove
want yes gateway 192.0.2.2 8080 "after --remove, as before"
mapfile -t started < <(jobs -p)
kill "${started[@]}" # the shell's own: the image has no kill program
exit "$failed"
