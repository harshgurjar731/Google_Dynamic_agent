#!/usr/bin/env bash
# Restores a nightly backup (written by backup.sh) from Cloud Storage onto this VM.
#
#   cd /opt/mdat && sudo bash deploy/gcp/restore.sh <YYYY-MM-DD>
#
# Overwrites the backend and Tool Service databases, both Temporal databases, the
# Tool Service modules, the compiled workflows and the runtime settings. The files
# it replaces are kept in /srv/mdat/backups/pre-restore-<timestamp>/. Neo4j is not
# in the logical backup: restore it from a data-disk snapshot if needed.
# The vault keys must match the backup: they come from Secret Manager, which is not
# rolled back.
set -euo pipefail

DATE="${1:-}"
[[ "$DATE" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || { echo "usage: sudo bash deploy/gcp/restore.sh <YYYY-MM-DD>" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
DATA=/srv/mdat
COMPOSE=(docker compose -f deploy/docker-compose.yml)
GCS_BUCKET="${GCS_BUCKET:-$(grep -E '^GCS_BUCKET=' deploy/.env | tail -1 | cut -d= -f2- | tr -d "'\"")}"
[ -n "$GCS_BUCKET" ] || { echo "GCS_BUCKET is not set in deploy/.env" >&2; exit 1; }
SRC="gs://$GCS_BUCKET/backups/$DATE"
STAGE="$DATA/backups/restore-$DATE"
KEEP="$DATA/backups/pre-restore-$(date -u +%Y%m%dT%H%M%SZ)"

# 1. Download and check completeness -----------------------------------------------
echo "==> Downloading $SRC"
rm -rf "$STAGE"; mkdir -p "$STAGE"
gcloud storage cp -r "$SRC/*" "$STAGE/" --quiet
for need in COMPLETE MANIFEST.txt temporal.dump temporal_visibility.dump dynamic_tools.tgz generated_workflows.tgz; do
  [ -f "$STAGE/$need" ] || { echo "The backup $DATE is incomplete ($need missing); nothing was changed." >&2; exit 1; }
done
ls "$STAGE"/sqlite/*.db >/dev/null 2>&1 || { echo "The backup $DATE has no SQLite databases; nothing was changed." >&2; exit 1; }
cat "$STAGE/MANIFEST.txt"

# 2. Confirm -------------------------------------------------------------------------
echo
echo "This REPLACES the current data on $(hostname) with the backup of $DATE."
read -r -p "Type the date ($DATE) to continue: " answer
[ "$answer" = "$DATE" ] || { echo "Cancelled; nothing was changed."; exit 1; }

# 3. Stop the stack, keep the current files ------------------------------------------
echo "==> Stopping the stack"
"${COMPOSE[@]}" down
mkdir -p "$KEEP"
cp -a "$DATA/data" "$KEEP/data"
mkdir -p "$KEEP/tool-service"
cp -a "$DATA/tool-service/db" "$DATA/tool-service/dynamic_tools" "$KEEP/tool-service/"
cp -a "$DATA/generated_workflows" "$KEEP/generated_workflows"
echo "    current files kept in $KEEP"

# 4. SQLite databases and settings ---------------------------------------------------
echo "==> Restoring the databases and files"
for f in "$STAGE"/sqlite/*.db; do
  name="$(basename "$f")"
  case "$name" in
    backend__*)      dest="$DATA/data/${name#backend__}" ;;
    tool-service__*) dest="$DATA/tool-service/db/${name#tool-service__}" ;;
    *) continue ;;
  esac
  rm -f "$dest" "$dest-wal" "$dest-shm"
  cp "$f" "$dest"
done
if [ -d "$STAGE/settings" ]; then cp "$STAGE"/settings/*.json "$DATA/data/" 2>/dev/null || true; fi
rm -rf "$DATA/tool-service/dynamic_tools"
tar xzf "$STAGE/dynamic_tools.tgz" -C "$DATA/tool-service"
rm -rf "$DATA/generated_workflows"
tar xzf "$STAGE/generated_workflows.tgz" -C "$DATA"

# 5. Temporal databases (postgres started alone) ------------------------------------
echo "==> Restoring the Temporal databases"
"${COMPOSE[@]}" up -d postgres
for _ in $(seq 1 60); do
  "${COMPOSE[@]}" exec -T postgres pg_isready -U temporal >/dev/null 2>&1 && break
  sleep 2
done
for name in temporal temporal_visibility; do
  "${COMPOSE[@]}" exec -T postgres psql -U temporal -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='$name'" | grep -q 1 \
    || "${COMPOSE[@]}" exec -T postgres createdb -U temporal "$name"
  "${COMPOSE[@]}" exec -T postgres pg_restore -U temporal -d "$name" --clean --if-exists --no-owner < "$STAGE/$name.dump"
done

# 6. Ownership and start ---------------------------------------------------------------
chown -R 10001:10001 "$DATA/data" "$DATA/generated_workflows" "$DATA/tool-service"
echo "==> Starting the stack"
"${COMPOSE[@]}" up -d
for _ in $(seq 1 60); do
  id="$("${COMPOSE[@]}" ps -q backend)"
  [ -n "$id" ] && [ "$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null)" = healthy ] && { echo "    backend healthy"; break; }
  sleep 5
done
rm -rf "$STAGE"
echo "Restored the backup of $DATE. Previous files: $KEEP"
