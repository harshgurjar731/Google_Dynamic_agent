#!/usr/bin/env bash
# VM startup script: set as the VM's `startup-script` metadata by 02_create_vm.sh
# and run by the guest agent at every boot. Idempotent: each step checks first.
#   1. Docker (official apt repository) + git, sqlite3, jq
#   2. Docker logging to Cloud Logging (gcplogs, dual logging keeps `docker logs`)
#   3. Google Cloud Ops Agent
#   4. The data disk mounted at /srv/mdat (formatted only when it has no filesystem)
#   5. The /srv/mdat directory tree and its owners
#   6. A 4 GB swapfile as a safety net
#   7. Kernel settings for Neo4j and file watchers
#   8. The systemd units from /opt/mdat/deploy/gcp/ when the repository is present
# Output goes to /var/log/mdat-setup.log (and the serial console).
set -euo pipefail

LOG=/var/log/mdat-setup.log
exec > >(tee -a "$LOG") 2>&1
echo "=== mdat VM setup $(date -u +%FT%TZ) ==="
trap 'echo "mdat setup FAILED at line $LINENO (exit $?)"' ERR

REPO=/opt/mdat
DATA=/srv/mdat
DEVICE=/dev/disk/by-id/google-mdat-data
export DEBIAN_FRONTEND=noninteractive

step() { echo "--> $*"; }

# 1. Docker -------------------------------------------------------------------
step "Docker"
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  . /etc/os-release
  case "${ID:-}" in ubuntu|debian) DOCKER_OS="$ID" ;; *) DOCKER_OS=ubuntu ;; esac  # Ubuntu (scripted VM) or Debian (console default)
  if [ ! -f /etc/apt/keyrings/docker.asc ]; then
    curl -fsSL "https://download.docker.com/linux/${DOCKER_OS}/gpg" -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
  fi
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${DOCKER_OS} ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
else
  echo "    Docker present"
fi
for pkg in git sqlite3 jq; do
  command -v "$pkg" >/dev/null 2>&1 || { apt-get update -y; apt-get install -y "$pkg"; }
done

# 2. Docker logging -----------------------------------------------------------
step "Docker daemon logging (gcplogs)"
WANT='{"log-driver":"gcplogs","log-opts":{"gcp-log-cmd":"false","labels":"com.docker.compose.service"}}'
if [ "$(jq -cS . /etc/docker/daemon.json 2>/dev/null || true)" != "$(echo "$WANT" | jq -cS .)" ]; then
  mkdir -p /etc/docker
  echo "$WANT" | jq . > /etc/docker/daemon.json
  systemctl restart docker
  echo "    daemon.json written, Docker restarted"
else
  echo "    unchanged"
fi

# 3. Ops Agent ----------------------------------------------------------------
step "Ops Agent"
if ! systemctl list-unit-files google-cloud-ops-agent.service >/dev/null 2>&1 \
   || ! systemctl is-enabled google-cloud-ops-agent >/dev/null 2>&1; then
  ( cd /tmp && curl -sSO https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh \
      && bash add-google-cloud-ops-agent-repo.sh --also-install )
else
  echo "    installed"
fi

# 4. Data disk ----------------------------------------------------------------
step "Data disk"
mkdir -p "$DATA"
if [ ! -e "$DEVICE" ]; then
  echo "    $DEVICE not attached; continuing without the data disk"
else
  if ! blkid "$DEVICE" >/dev/null 2>&1; then
    echo "    no filesystem on $DEVICE: formatting ext4"
    mkfs.ext4 -m 0 -E lazy_itable_init=0,lazy_journal_init=0,discard "$DEVICE"
  fi
  UUID="$(blkid -s UUID -o value "$DEVICE")"
  if ! grep -q "UUID=$UUID" /etc/fstab; then
    echo "UUID=$UUID $DATA ext4 discard,defaults,nofail 0 2" >> /etc/fstab
    echo "    fstab entry added"
  fi
  mountpoint -q "$DATA" || mount "$DATA"
  echo "    mounted at $DATA"
fi

# 5. Directories --------------------------------------------------------------
step "Directories under $DATA"
mkdir -p "$DATA"/{data,uploads,generated_workflows,tool-service/db,tool-service/dynamic_tools} \
         "$DATA"/{neo4j/data,neo4j/logs,postgres,caddy/data,caddy/config,backups,secrets}
chown -R 10001:10001 "$DATA"/data "$DATA"/uploads "$DATA"/generated_workflows "$DATA"/tool-service
chown -R 7474:7474 "$DATA"/neo4j
chown -R 70:70 "$DATA"/postgres
chown 0:0 "$DATA"/secrets && chmod 0700 "$DATA"/secrets

# 6. Swap ---------------------------------------------------------------------
step "Swap"
if ! swapon --show=NAME --noheadings | grep -q '^/swapfile$'; then
  [ -f /swapfile ] || { fallocate -l 4G /swapfile; chmod 600 /swapfile; mkswap /swapfile; }
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  echo "    4 GB swapfile on"
else
  echo "    swap on"
fi

# 7. Kernel settings ----------------------------------------------------------
step "sysctl"
cat > /etc/sysctl.d/90-mdat.conf <<'EOF'
vm.swappiness=10
vm.max_map_count=262144
fs.inotify.max_user_watches=524288
EOF
sysctl --system >/dev/null

# 8. systemd units ------------------------------------------------------------
step "systemd units"
if [ -d "$REPO/deploy/gcp" ]; then
  for unit in mdat.service mdat-backup.service mdat-backup.timer; do
    install -m 0644 "$REPO/deploy/gcp/$unit" "/etc/systemd/system/$unit"
  done
  systemctl daemon-reload
  echo "    installed from $REPO/deploy/gcp"
else
  echo "    $REPO not cloned yet; deploy.sh installs the units"
fi

echo "=== mdat VM setup done $(date -u +%FT%TZ) ==="
