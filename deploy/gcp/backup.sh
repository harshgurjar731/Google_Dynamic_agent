#!/usr/bin/env bash
# Nightly logical backup of everything stateful to Cloud Storage, on top of the
# daily data-disk snapshots. Run by mdat-backup.service (timer: 01:30 UTC) or by hand:
#
#   cd /opt/mdat && sudo bash deploy/gcp/backup.sh
#
# Writes gs://$GCS_BUCKET/backups/<YYYY-MM-DD>/:
#   sqlite/*.db              online backups (sqlite3 .backup) of the backend and Tool Service databases
#   temporal.dump, temporal_visibility.dump   pg_dump -Fc of both Temporal databases
#   dynamic_tools.tgz        Tool Service modules plus its settings / MCP registry
#   generated_workflows.tgz  compiled workflow modules
#   settings/*.json          runtime settings and the model catalog
#   MANIFEST.txt             sizes (incl. the Neo4j data size; Neo4j relies on the disk snapshot)
#   COMPLETE                 written last; restore.sh refuses a folder without it
# Exits non-zero on failure, so the systemd unit fails and the journal (forwarded by
# the Ops Agent) shows it; alert on `mdat-backup` failures with a log-based alert.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
DATA=/srv/mdat
COMPOSE=(docker compose -f deploy/docker-compose.yml)
DATE="$(date -u +%F)"
DIR="$DATA/backups/$DATE"
KEEP_LOCAL_DAYS="${KEEP_LOCAL_DAYS:-3}"

log() { echo "$*"; logger -t mdat-backup -- "$*" 2>/dev/null || true; }
trap 'log "FAILED at line $LINENO (exit $?) for $DATE"' ERR

if [ -z "${GCS_BUCKET:-}" ] && [ -f deploy/.env ]; then
  GCS_BUCKET="$(grep -E '^GCS_BUCKET=' deploy/.env | tail -1 | cut -d= -f2- | tr -d "'\"")"
fi
[ -n "${GCS_BUCKET:-}" ] || { log "GCS_BUCKET is not set"; exit 1; }
command -v sqlite3 >/dev/null || { log "sqlite3 is missing (apt-get install -y sqlite3)"; exit 1; }

rm -rf "$DIR"
mkdir -p "$DIR/sqlite" "$DIR/settings"

# 1. SQLite online backups (consistent while the services run) -------------------
for db in "$DATA"/data/*.db "$DATA"/tool-service/db/*.db; do
  [ -f "$db" ] || continue
  prefix="backend"
  if [[ "$db" == "$DATA/tool-service/"* ]]; then prefix="tool-service"; fi
  sqlite3 "$db" ".backup '$DIR/sqlite/${prefix}__$(basename "$db")'"
done

# 2. Temporal databases -----------------------------------------------------------
for name in temporal temporal_visibility; do
  "${COMPOSE[@]}" exec -T postgres pg_dump -U temporal -Fc "$name" > "$DIR/$name.dump"
done

# 3. Tool Service modules and settings, compiled workflows ---------------------------
ts_items=(dynamic_tools)
for f in db/runtime_settings.json db/mcp_registry.json; do
  if [ -f "$DATA/tool-service/$f" ]; then ts_items+=("$f"); fi
done
tar czf "$DIR/dynamic_tools.tgz" -C "$DATA/tool-service" "${ts_items[@]}"
tar czf "$DIR/generated_workflows.tgz" -C "$DATA" generated_workflows
for f in "$DATA"/data/*.json; do
  if [ -f "$f" ]; then cp "$f" "$DIR/settings/"; fi
done

# 4. Manifest (Neo4j Community has no online dump: it relies on the disk snapshot) ----
{
  echo "date=$DATE"
  echo "host=$(hostname)"
  echo "created=$(date -u +%FT%TZ)"
  echo "neo4j_data_size=$(du -sh "$DATA/neo4j/data" 2>/dev/null | cut -f1)"
  (cd "$DIR" && find . -type f ! -name MANIFEST.txt -printf '%s\t%p\n' | sort -k2)
} > "$DIR/MANIFEST.txt"
date -u +%FT%TZ > "$DIR/COMPLETE"

# 5. Upload, then prune local copies ---------------------------------------------------
gcloud storage cp -r "$DIR"/* "gs://$GCS_BUCKET/backups/$DATE/" --quiet
find "$DATA/backups" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??' -mtime +"$KEEP_LOCAL_DAYS" -exec rm -rf {} +

log "OK backup $DATE -> gs://$GCS_BUCKET/backups/$DATE/ ($(du -sh "$DIR" | cut -f1))"
