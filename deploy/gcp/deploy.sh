#!/usr/bin/env bash
# Builds and (re)starts the stack on the VM, with the secrets pulled from Secret
# Manager and a Google pre-flight check. Run on the VM, as root, in the checkout:
#
#   cd /opt/mdat && sudo bash deploy/gcp/deploy.sh
#
# SECRETS_SOURCE in deploy/.env picks where the six secrets come from:
#   secret-manager (default)  read from Secret Manager into deploy/.env; a .env value
#                             that differs from Secret Manager stops the run unless
#                             SECRETS_OVERWRITE=true (protects the vault key and DB passwords)
#   env                       kept in deploy/.env only (testing, no Secret Manager access);
#                             blank ones are generated once and written there
#
# Steps: deploy/.env present -> secrets (Secret Manager or deploy/.env) into deploy/.env (0600)
# -> required values -> data folders -> build -> pre-flight (verify_google_setup.py
# --platform --skip temporal) -> up -d -> wait for postgres, Temporal and /health
# -> systemd units -> print the URL. Secret values are never printed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
ENV_FILE="deploy/.env"
COMPOSE=(docker compose -f deploy/docker-compose.yml)
DATA=/srv/mdat
WAIT_SECONDS="${WAIT_SECONDS:-300}"

say()  { printf '==> %s\n' "$*"; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# 1. Root and deploy/.env ------------------------------------------------------
[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash deploy/gcp/deploy.sh"
command -v docker >/dev/null || die "Docker is missing; the VM startup script (03_vm_setup.sh) installs it"
command -v gcloud >/dev/null || die "gcloud is missing (it ships with Google's Ubuntu images)"
if [ ! -f "$ENV_FILE" ]; then
  cp deploy/.env.example "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  cat >&2 <<EOF
Created $ENV_FILE from the example. Edit it, then run this script again:
  PUBLIC_HOST, GOOGLE_CLOUD_PROJECT, GCS_BUCKET, DOCAI_LAYOUT_PROCESSOR_ID,
  DOCAI_OCR_PROCESSOR_ID, ADMIN_EMAIL (and MODEL_ARMOR_TEMPLATE if you created one).
Leave every secret blank.
EOF
  exit 1
fi
chmod 600 "$ENV_FILE"

env_get() {  # value of KEY in deploy/.env (quotes stripped), empty when absent
  python3 - "$ENV_FILE" "$1" <<'PY'
import sys
path, key = sys.argv[1], sys.argv[2]
val = ""
for line in open(path, encoding="utf-8"):
    s = line.strip()
    if s.startswith(key + "="):
        val = s[len(key) + 1:].strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
print(val, end="")
PY
}

env_set() {  # replace or add KEY=<value read from stdin>; the value never reaches argv or the terminal
  python3 -c '
import sys
path, key = sys.argv[1], sys.argv[2]
value = sys.stdin.read().strip()
quoted = "\x27" + value + "\x27" if value and "\x27" not in value else value
lines = open(path, encoding="utf-8").read().splitlines()
out, done = [], False
for line in lines:
    if line.strip().startswith(key + "=") and not done:
        out.append(f"{key}={quoted}"); done = True
    elif line.strip().startswith(key + "="):
        continue
    else:
        out.append(line)
if not done:
    out.append(f"{key}={quoted}")
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
' "$ENV_FILE" "$1"
}

PROJECT="$(env_get GOOGLE_CLOUD_PROJECT)"
[ -n "$PROJECT" ] && [ "$PROJECT" != "your-project-id" ] || die "set GOOGLE_CLOUD_PROJECT in $ENV_FILE"

# 2. Secrets from Secret Manager -------------------------------------------------
gen_secret() {  # same generators as 01_bootstrap_project.sh
  case "$1" in
    mdat-vault-master-keys|mdat-remote-server-secret-key)
      python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode(), end="")' ;;
    mdat-neo4j-password|mdat-postgres-password)
      openssl rand -hex 16 | tr -d '\n' ;;
    mdat-internal-api-token)
      openssl rand -base64 36 | tr '+/' '-_' | tr -d '\n' ;;
    mdat-admin-initial-password)
      python3 -c '
import secrets, string
classes = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!#%+-.=?@_"]
alphabet = "".join(classes)
while True:
    pw = "".join(secrets.choice(alphabet) for _ in range(20))
    if all(any(c in cls for c in pw) for cls in classes):
        print(pw, end=""); break' ;;
  esac
}

SECRET_MAP=(
  "VAULT_MASTER_KEYS:mdat-vault-master-keys"
  "REMOTE_SERVER_SECRET_KEY:mdat-remote-server-secret-key"
  "NEO4J_PASSWORD:mdat-neo4j-password"
  "POSTGRES_PASSWORD:mdat-postgres-password"
  "INTERNAL_API_TOKEN:mdat-internal-api-token"
  "ADMIN_INITIAL_PASSWORD:mdat-admin-initial-password"
)
SECRETS_SOURCE="$(env_get SECRETS_SOURCE)"; SECRETS_SOURCE="${SECRETS_SOURCE:-secret-manager}"
SECRETS_OVERWRITE="$(env_get SECRETS_OVERWRITE)"

case "$SECRETS_SOURCE" in
env)
  say "Secrets from $ENV_FILE (SECRETS_SOURCE=env, Secret Manager not used)"
  for pair in "${SECRET_MAP[@]}"; do
    key="${pair%%:*}"; name="${pair#*:}"
    if [ -n "$(env_get "$key")" ]; then
      echo "    $key kept"
    else
      gen_secret "$name" | env_set "$key"
      echo "    $key generated"
    fi
  done
  echo "    keep a copy of deploy/.env somewhere safe: VAULT_MASTER_KEYS is the only way to read the vault"
  ;;
secret-manager)
  say "Secrets from Secret Manager (project $PROJECT)"
  for pair in "${SECRET_MAP[@]}"; do
    key="${pair%%:*}"; name="${pair#*:}"
    current="$(env_get "$key")"
    if value="$(gcloud secrets versions access latest --secret "$name" --project "$PROJECT" 2>/dev/null)" && [ -n "$value" ]; then
      if [ -n "$current" ] && [ "$current" != "$value" ] && [ "$SECRETS_OVERWRITE" != "true" ]; then
        die "$key in $ENV_FILE differs from secret $name. Replacing it would lock the stack out of
       data made with the current value (the vault, Neo4j, PostgreSQL). Either upload the .env
       values to Secret Manager first (deploy/gcp/README.md, \"Secrets kept in deploy/.env\"),
       or set SECRETS_OVERWRITE=true in $ENV_FILE to take the Secret Manager values."
      fi
      printf '%s' "$value" | env_set "$key"
      echo "    $key <- $name"
    else
      echo "    $name has no readable version: generating one"
      value="$(gen_secret "$name")"
      if printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- --project "$PROJECT" >/dev/null 2>&1; then
        printf '%s' "$value" | env_set "$key"
        echo "    $key <- $name (new version added)"
      else
        die "could not read or add a version of secret $name. The VM's service account needs
       roles/secretmanager.secretAccessor (and secretVersionAdder to create versions).
       Run deploy/gcp/01_bootstrap_project.sh from a workstation as a project owner, then retry,
       or set SECRETS_SOURCE=env in $ENV_FILE to keep the secrets in that file (testing)."
      fi
    fi
    unset value current
  done
  ;;
*)
  die "SECRETS_SOURCE must be secret-manager or env (it is '$SECRETS_SOURCE')" ;;
esac
chmod 600 "$ENV_FILE"

# 3. Required non-secret values ---------------------------------------------------
say "Settings"
HOST="$(env_get PUBLIC_HOST)"
for key in PUBLIC_HOST GOOGLE_CLOUD_PROJECT GCS_BUCKET; do
  v="$(env_get "$key")"
  [ -n "$v" ] && [[ "$v" != *example.com ]] && [[ "$v" != your-project-id* ]] || die "set $key in $ENV_FILE"
done
[ -n "$(env_get PUBLIC_URL)" ] || printf 'https://%s' "$HOST" | env_set PUBLIC_URL
[ -n "$(env_get CORS_ORIGINS)" ] || printf 'https://%s' "$HOST" | env_set CORS_ORIGINS
[ -n "$(env_get DOCAI_LAYOUT_PROCESSOR_ID)" ] || echo "    warning: DOCAI_LAYOUT_PROCESSOR_ID is empty (library ingestion falls back to text extraction)"
echo "    PUBLIC_HOST=$HOST"

# Temporal frontend mTLS for remote workers (off by default; see temporal/issue-worker-cert.sh)
TLS_DIR="$DATA/secrets/temporal"
TLS_KEYS=(TEMPORAL_TLS_SERVER_CERT_PATH TEMPORAL_TLS_SERVER_KEY_PATH TEMPORAL_TLS_CA_PATH
          TEMPORAL_TLS_INTERNAL_CERT_PATH TEMPORAL_TLS_INTERNAL_KEY_PATH TEMPORAL_TLS_SERVER_NAME
          TEMPORAL_TLS_REQUIRE_CLIENT_AUTH TEMPORAL_TLS_CERT TEMPORAL_TLS_KEY TEMPORAL_TLS_CA)
if [ "$(env_get TEMPORAL_EXPOSE_TLS)" = "true" ]; then
  for f in ca.crt server.crt server.key internal.crt internal.key; do
    [ -f "$TLS_DIR/$f" ] || die "TEMPORAL_EXPOSE_TLS=true but $TLS_DIR/$f is missing: run
       sudo bash deploy/gcp/temporal/issue-worker-cert.sh <worker-name>   first"
  done
  printf '/etc/temporal/tls/server.crt'   | env_set TEMPORAL_TLS_SERVER_CERT_PATH
  printf '/etc/temporal/tls/server.key'   | env_set TEMPORAL_TLS_SERVER_KEY_PATH
  printf '/etc/temporal/tls/ca.crt'       | env_set TEMPORAL_TLS_CA_PATH
  printf '/etc/temporal/tls/internal.crt' | env_set TEMPORAL_TLS_INTERNAL_CERT_PATH
  printf '/etc/temporal/tls/internal.key' | env_set TEMPORAL_TLS_INTERNAL_KEY_PATH
  printf 'temporal' | env_set TEMPORAL_TLS_SERVER_NAME
  printf 'true'     | env_set TEMPORAL_TLS_REQUIRE_CLIENT_AUTH
  # The backend's own worker and client use the internal certificate (base64 in deploy/.env, 0600).
  base64 -w0 < "$TLS_DIR/internal.crt" | env_set TEMPORAL_TLS_CERT
  base64 -w0 < "$TLS_DIR/internal.key" | env_set TEMPORAL_TLS_KEY
  base64 -w0 < "$TLS_DIR/ca.crt"       | env_set TEMPORAL_TLS_CA
  [ -n "$(env_get TEMPORAL_PUBLISH)" ] || printf '7233' | env_set TEMPORAL_PUBLISH
  echo "    Temporal frontend: mTLS required, published on $(env_get TEMPORAL_PUBLISH)"
else
  for key in "${TLS_KEYS[@]}"; do printf '' | env_set "$key"; done
  pub="$(env_get TEMPORAL_PUBLISH)"
  if [ -n "$pub" ] && [[ "$pub" != 127.0.0.1:* ]]; then
    die "TEMPORAL_PUBLISH=$pub would expose Temporal without authentication: set TEMPORAL_EXPOSE_TLS=true
       (after deploy/gcp/temporal/issue-worker-cert.sh) or remove TEMPORAL_PUBLISH"
  fi
fi
chmod 600 "$ENV_FILE"

# 4. Data folders on the data disk -------------------------------------------------
say "Data folders under $DATA"
mountpoint -q "$DATA" || echo "    warning: $DATA is not a mount point (data disk missing?); continuing on the boot disk"
mkdir -p "$DATA"/{data,uploads,generated_workflows,tool-service/db,tool-service/dynamic_tools,tool-service/documents} \
         "$DATA"/{neo4j/data,neo4j/logs,postgres,caddy/data,caddy/config,backups,secrets/temporal}
# Seed compiled workflows shipped in the repository, never overwriting the data disk's copies.
if [ -d generated_workflows ]; then
  cp -rn generated_workflows/. "$DATA/generated_workflows/" 2>/dev/null || true
fi
chown -R 10001:10001 "$DATA"/data "$DATA"/uploads "$DATA"/generated_workflows "$DATA"/tool-service
chown -R 7474:7474 "$DATA"/neo4j
chown -R 70:70 "$DATA"/postgres
chmod 700 "$DATA"/secrets
chmod 755 "$DATA"/secrets/temporal   # mounted read-only into temporal and temporal-ui; keys stay 0600

# 5. Build ------------------------------------------------------------------------
say "Building images"
"${COMPOSE[@]}" build

# 6. Pre-flight -------------------------------------------------------------------
say "Pre-flight: verify_google_setup.py --platform (Temporal checked after start)"
if ! "${COMPOSE[@]}" run --rm --no-deps -T backend python scripts/verify_google_setup.py --platform --skip temporal; then
  die "the Google pre-flight failed; fix what it lists (fix: lines), then run deploy.sh again"
fi

# 7. Start ------------------------------------------------------------------------
say "Starting the stack"
"${COMPOSE[@]}" up -d --remove-orphans

# 8. Wait for health --------------------------------------------------------------
health_of() {  # health (or state) of a compose service's container
  local id; id="$("${COMPOSE[@]}" ps -q "$1")"
  [ -n "$id" ] && docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id"
}
postgres_ok() { [ "$(health_of postgres)" = healthy ]; }
temporal_ok() {
  "${COMPOSE[@]}" exec -T temporal sh -c     'temporal operator cluster health --address temporal:7233 2>/dev/null || tctl --address temporal:7233 cluster health'     2>/dev/null | grep -q SERVING
}
backend_ok() {
  [ "$(health_of backend)" = healthy ] && "${COMPOSE[@]}" exec -T backend python -c     "import json,urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4))['status'])"     2>/dev/null | grep -q healthy
}
wait_for() {  # label, check function
  local deadline=$((SECONDS + WAIT_SECONDS))
  until "$2" >/dev/null 2>&1; do
    [ $SECONDS -lt $deadline ] || die "$1 not ready after ${WAIT_SECONDS}s; see: docker compose -f deploy/docker-compose.yml logs $1"
    sleep 5
  done
  echo "    $1 ready"
}
say "Waiting for the services (max ${WAIT_SECONDS}s each)"
wait_for postgres postgres_ok
wait_for temporal temporal_ok
wait_for backend backend_ok
# Through the proxy. Caddy redirects plain HTTP to HTTPS for a domain, so ask HTTPS on
# this machine. Not fatal: the certificate needs the DNS A record to point here first.
if curl -fsS --max-time 20 --resolve "${HOST}:443:127.0.0.1" -H 'Accept: application/json' "https://${HOST}/health" | grep -q healthy; then
  echo "    https://${HOST}/health is healthy through the proxy"
else
  echo "    warning: https://${HOST}/health did not answer yet. Check that the DNS A record of ${HOST}"
  echo "             points at this VM's IP, then: docker compose -f deploy/docker-compose.yml logs proxy"
fi

# 9. systemd units ------------------------------------------------------------------
say "systemd units"
for unit in mdat.service mdat-backup.service mdat-backup.timer; do
  install -m 0644 "deploy/gcp/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable mdat.service >/dev/null
systemctl enable --now mdat-backup.timer >/dev/null
echo "    mdat.service enabled (starts the stack at boot); mdat-backup.timer enabled (01:30 UTC)"

# 10. Done ----------------------------------------------------------------------------
ADMIN="$(env_get ADMIN_EMAIL)"
if [ "$SECRETS_SOURCE" = env ]; then
  ADMIN_PW_HINT="sudo grep '^ADMIN_INITIAL_PASSWORD=' $ROOT/$ENV_FILE"
else
  ADMIN_PW_HINT="gcloud secrets versions access latest --secret mdat-admin-initial-password --project ${PROJECT}"
fi
cat <<EOF

Deployed: https://${HOST}
Admin sign-in: https://${HOST}/admin/login as ${ADMIN}
The initial password (it must be changed at the first sign-in):
  ${ADMIN_PW_HINT}
Logs: docker compose -f deploy/docker-compose.yml logs -f backend   (also in Cloud Logging)
EOF
