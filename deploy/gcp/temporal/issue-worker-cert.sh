#!/usr/bin/env bash
# Issues mTLS client certificates for remote workflow workers that connect to this
# VM's Temporal frontend (08_google_cloud/04). Run on the VM, as root:
#
#   sudo bash deploy/gcp/temporal/issue-worker-cert.sh <worker-name> [--force]
#
# First run: creates the private CA (10 years), the frontend's server certificate
# (SAN: temporal, localhost, 127.0.0.1, the VM's external IP and PUBLIC_HOST) and an
# "internal" client certificate the stack itself uses (backend, Temporal UI, health
# checks) once the frontend requires client certificates. Every run: issues
# <worker-name>.crt/.key (1 year) signed by the CA and prints the base64 values for
# TEMPORAL_TLS_CERT, TEMPORAL_TLS_KEY and TEMPORAL_TLS_CA (the remote package's .env).
#
# To turn mTLS on for the frontend: set TEMPORAL_EXPOSE_TLS=true in deploy/.env, run
# deploy/gcp/deploy.sh, and open the mdat-allow-temporal-workers firewall rule for
# the worker's IP only (02_create_vm.sh, TEMPORAL_WORKER_CIDRS).
# Files live in /srv/mdat/secrets/temporal/. The CA key never leaves the VM.
set -euo pipefail

NAME="${1:-}"
FORCE="${2:-}"
[[ "$NAME" =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || { echo "usage: sudo bash deploy/gcp/temporal/issue-worker-cert.sh <worker-name> [--force]   (lowercase letters, digits, -)" >&2; exit 2; }
[ "$NAME" != "internal" ] && [ "$NAME" != "server" ] && [ "$NAME" != "ca" ] || { echo "'$NAME' is reserved" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
command -v openssl >/dev/null || { echo "openssl is missing" >&2; exit 1; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
DIR=/srv/mdat/secrets/temporal
TEMPORAL_UID=1000   # the temporal and temporal-ui images run as uid 1000
umask 077
mkdir -p "$DIR"
chmod 0755 "$DIR"   # mounted read-only into temporal and temporal-ui; keys stay 0600

PUBLIC_HOST="$(grep -E '^PUBLIC_HOST=' "$ROOT/deploy/.env" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "'\"" || true)"
VM_IP="$(curl -fsS --max-time 3 -H 'Metadata-Flavor: Google' \
  http://169.254.169.254/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip 2>/dev/null || true)"

issue() {  # name, days, extendedKeyUsage, SAN
  local name="$1" days="$2" eku="$3" san="$4" ext
  ext="$DIR/$name.ext"
  {
    echo "basicConstraints=CA:FALSE"
    echo "keyUsage=digitalSignature,keyEncipherment"
    echo "extendedKeyUsage=$eku"
    if [ -n "$san" ]; then echo "subjectAltName=$san"; fi
  } > "$ext"
  openssl req -new -newkey rsa:2048 -nodes -keyout "$DIR/$name.key" -subj "/CN=$name" -out "$DIR/$name.csr"
  openssl x509 -req -in "$DIR/$name.csr" -CA "$DIR/ca.crt" -CAkey "$DIR/ca.key" -CAcreateserial \
    -days "$days" -sha256 -extfile "$ext" -out "$DIR/$name.crt"
  rm -f "$DIR/$name.csr" "$ext"
  chmod 0600 "$DIR/$name.key"; chmod 0644 "$DIR/$name.crt"
}

# 1. CA, server and internal certificates (once) -----------------------------------
if [ ! -f "$DIR/ca.key" ]; then
  echo "==> Creating the private CA in $DIR"
  openssl req -x509 -newkey rsa:4096 -days 3650 -nodes -sha256 \
    -keyout "$DIR/ca.key" -out "$DIR/ca.crt" -subj "/CN=mdat-temporal-ca"
  chmod 0600 "$DIR/ca.key"; chmod 0644 "$DIR/ca.crt"
  san="DNS:temporal,DNS:localhost,IP:127.0.0.1"
  if [ -n "$PUBLIC_HOST" ]; then san="$san,DNS:$PUBLIC_HOST"; fi
  if [ -n "$VM_IP" ]; then san="$san,IP:$VM_IP"; fi
  issue server 825 serverAuth,clientAuth "$san"
  issue internal 825 clientAuth ""
  # The Temporal server and UI read these keys as uid 1000.
  chown "$TEMPORAL_UID" "$DIR/server.key" "$DIR/internal.key"
  echo "    CA, server certificate (SAN $san) and internal client certificate created"
fi

# 2. The worker certificate ------------------------------------------------------------
if [ -f "$DIR/$NAME.crt" ] && [ "$FORCE" != "--force" ]; then
  echo "A certificate for '$NAME' already exists ($DIR/$NAME.crt). Use --force to replace it." >&2
  exit 1
fi
issue "$NAME" 365 clientAuth ""
echo "==> Issued $DIR/$NAME.crt (valid 1 year)"

b64() { base64 -w0 < "$1"; }
cat <<EOF

Paste into the remote worker package's .env (these lines contain a private key: send them securely):
TEMPORAL_ADDRESS=${PUBLIC_HOST:-${VM_IP:-<vm-address>}}:7233
TEMPORAL_TLS_CERT=$(b64 "$DIR/$NAME.crt")
TEMPORAL_TLS_KEY=$(b64 "$DIR/$NAME.key")
TEMPORAL_TLS_CA=$(b64 "$DIR/ca.crt")

On this VM, if not done yet: set TEMPORAL_EXPOSE_TLS=true in deploy/.env and run deploy/gcp/deploy.sh;
open tcp:7233 only for the worker's IP (TEMPORAL_WORKER_CIDRS with 02_create_vm.sh).
EOF
