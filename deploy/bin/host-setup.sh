#!/usr/bin/env bash
# Prepares a new Ubuntu 24.04 machine (runbook step 10). Run once as root; safe to repeat.
# NOT RUN YET on a real machine: it was read and checked with shellcheck only.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
. /etc/os-release
[ "$ID $VERSION_ID" = "ubuntu 24.04" ] || { echo "this script is for Ubuntu 24.04" >&2; exit 1; }
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
[ "$ROOT" = /opt/lease-rag ] || { echo "the files belong in /opt/lease-rag" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive

# Outbound traffic is TCP 443 only: the package sources must be https (section 6.4).
sed -i 's|http://|https://|g' /etc/apt/sources.list /etc/apt/sources.list.d/*.list \
  /etc/apt/sources.list.d/*.sources 2> /dev/null || true
apt-get update
apt-get install --yes ca-certificates curl gnupg age jq openssl iptables python3 pipx \
  unattended-upgrades clamav-freshclam
install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc |
  grep -q '^fpr:*9DC858229FC7DD38854AE2D88D81803C0EBFCD88:' ||
  { echo "Docker's signing key is not the published one" >&2; exit 1; }
printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu %s stable\n' \
  "$(dpkg --print-architecture)" "$VERSION_CODENAME" > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install --yes docker-ce docker-ce-cli containerd.io docker-compose-plugin
PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install oci-cli

# Security updates every day. Docker is not among them: it is updated by hand, in a quiet hour.
printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' \
  > /etc/apt/apt.conf.d/20auto-upgrades
timedatectl set-timezone Etc/UTC

install -d -m 0755 /etc/lease-rag
install -d -m 0700 /var/lib/lease-rag
[ -e /etc/lease-rag/settings.env ] ||
  install -m 0644 "$ROOT/deploy/settings.env.example" /etc/lease-rag/settings.env

# No swap and no core dumps: memory with secrets or contract text is not written to the disk.
swapoff -a
sed -i '/\sswap\s/d' /etc/fstab
printf 'kernel.core_pattern=|/bin/false\nfs.suid_dumpable=0\n' > /etc/sysctl.d/60-lease-rag.conf
sysctl --system > /dev/null

install -m 0644 "$ROOT"/deploy/systemd/*.service "$ROOT"/deploy/systemd/*.timer /etc/systemd/system/
install -D -m 0644 "$ROOT/deploy/systemd/docker.service.d-lease-rag.conf" /etc/systemd/system/docker.service.d/lease-rag.conf
systemctl daemon-reload
systemctl enable --now clamav-freshclam docker
systemctl enable lease-rag-secrets.service lease-rag-firewall.service lease-rag.service
echo "Next: fill in /etc/lease-rag/settings.env, copy release.env and tls.crt there (runbook)."
echo "The backup and monitoring timers are NOT on yet (runbook steps 12 and 13)."
