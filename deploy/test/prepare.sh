#!/usr/bin/env bash
# Files of the local test (see local.sh): settings, a fake vault, a certificate, a backup key.
set -euo pipefail
umask 022
disk="$1"; memory="$2"; port="$3"; model="$4"
mkdir -p "$disk"/{etc,oracle/vault,oracle/bucket,state,clamav,offline}
chmod 0711 "$memory"
name=lease.synthetic.example
openssl req -x509 -newkey rsa:2048 -nodes -days 90 -subj "/CN=$name" -addext "subjectAltName=DNS:$name" \
  -keyout "$disk/oracle/vault/LEASE_TLS_KEY" -out "$disk/etc/tls.crt" 2> /dev/null
awk '!/^#/ && $2 == "password" { print $1 }' deploy/secrets.list | while read -r secret; do
  openssl rand -hex 24 | tr -d '\n' > "$disk/oracle/vault/$secret"
done
printf 'synthetic-no-provider-key' > "$disk/oracle/vault/LEASE_LLM_API_KEY"
[ -e "$disk/offline/backup.key" ] || age-keygen -o "$disk/offline/backup.key" 2> /dev/null
age-keygen -y "$disk/offline/backup.key" > "$disk/etc/backup.pub"
sed -e "s|^LEASE_ACCESS_OPTION=.*|LEASE_ACCESS_OPTION=vpn|" \
  -e "s|^LEASE_ALLOWED_SOURCES=.*|LEASE_ALLOWED_SOURCES=\"172.16.0.0/12 192.168.0.0/16 10.0.0.0/8\"|" \
  -e "s|^LEASE_BIND_ADDRESS=.*|LEASE_BIND_ADDRESS=127.0.0.1|" \
  -e "s|^LEASE_HTTPS_PORT=.*|LEASE_HTTPS_PORT=$port|" \
  -e "s|^LEASE_HOST_NAME=.*|LEASE_HOST_NAME=$name|" \
  -e "s|^LEASE_ORIGIN=.*|LEASE_ORIGIN=https://$name:$port|" \
  -e "s|^LEASE_TLS_CERT_FILE=.*|LEASE_TLS_CERT_FILE=$disk/etc/tls.crt|" \
  -e "s|^LEASE_MODEL_HOST=.*|LEASE_MODEL_HOST=$model|" \
  -e "s|^LEASE_MODEL_PATH=.*|LEASE_MODEL_PATH=/v1|" \
  -e "s|^LEASE_LLM_MODEL=.*|LEASE_LLM_MODEL=synthetic|" \
  -e "s|^LEASE_GATEWAY_RESOLVER=.*|LEASE_GATEWAY_RESOLVER=1.1.1.1|" \
  -e "s|^LEASE_DB_SHARED_BUFFERS=.*|LEASE_DB_SHARED_BUFFERS=128MB|" \
  -e "s|^LEASE_SECRETS_DIR=.*|LEASE_SECRETS_DIR=$memory/lease-rag/secrets|" \
  -e "s|^LEASE_DB_TLS_DIR=.*|LEASE_DB_TLS_DIR=$memory/lease-rag/db-tls|" \
  -e "s|^LEASE_CLAMAV_DB_DIR=.*|LEASE_CLAMAV_DB_DIR=$disk/clamav|" \
  -e "s|^LEASE_STATE_DIR=.*|LEASE_STATE_DIR=$disk/state|" \
  -e "s|^LEASE_OCI_COMPARTMENT_ID=.*|LEASE_OCI_COMPARTMENT_ID=synthetic-compartment|" \
  -e "s|^LEASE_OCI_VAULT_ID=.*|LEASE_OCI_VAULT_ID=synthetic-vault|" \
  -e "s|^LEASE_OCI_NAMESPACE=.*|LEASE_OCI_NAMESPACE=synthetic|" \
  -e "s|^LEASE_BACKUP_RECIPIENTS=.*|LEASE_BACKUP_RECIPIENTS=$disk/etc/backup.pub|" \
  deploy/settings.env.example > "$disk/etc/settings.env"
echo "prepared"
