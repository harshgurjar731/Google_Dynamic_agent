#!/usr/bin/env bash
# Creates the network pieces, the data disk, the snapshot policy and the
# Compute Engine VM for the platform. Run after 01_bootstrap_project.sh, from a
# workstation authenticated as a project owner, in the repository root:
#
#   PROJECT_ID=<id> ZONE=us-central1-a MACHINE_TYPE=n2-standard-8 bash deploy/gcp/02_create_vm.sh
#   PROJECT_ID=<id> bash deploy/gcp/02_create_vm.sh --from-snapshot <snapshot-name>   # disaster recovery
#
# Environment:
#   PROJECT_ID     (required)
#   ZONE           (default us-central1-a); the region is derived from it
#   MACHINE_TYPE   (default n2-standard-8; n2-standard-4 for a demo, see 08_google_cloud/05)
#   DATA_DISK_GB   (default 200)
#   VM_NAME        (default mdat-vm)
#   NETWORK        (default default)
#   TEMPORAL_WORKER_CIDRS  optional, comma-separated: opens tcp:7233 to remote
#                  workflow workers from these addresses only (mTLS is enforced by Temporal).
#                  Re-running replaces the rule's ranges: always pass the complete list.
#
# Each step is skipped when its resource already exists. Creates billable resources.
set -euo pipefail

FROM_SNAPSHOT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --from-snapshot) FROM_SNAPSHOT="${2:?--from-snapshot needs a snapshot name}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
ZONE="${ZONE:-us-central1-a}"
REGION="${ZONE%-*}"
MACHINE_TYPE="${MACHINE_TYPE:-n2-standard-8}"
DATA_DISK_GB="${DATA_DISK_GB:-200}"
VM_NAME="${VM_NAME:-mdat-vm}"
NETWORK="${NETWORK:-default}"
TEMPORAL_WORKER_CIDRS="${TEMPORAL_WORKER_CIDRS:-}"
SA_EMAIL="mdat-runtime@${PROJECT_ID}.iam.gserviceaccount.com"
SETUP_SCRIPT="deploy/gcp/03_vm_setup.sh"

say()   { printf '==> %s\n' "$*"; }
skip()  { printf '    skip: %s\n' "$*"; }
done_() { printf '    done: %s\n' "$*"; }
gc()    { gcloud --project "$PROJECT_ID" --quiet "$@"; }

[ -f "$SETUP_SCRIPT" ] || { echo "Run this from the repository root ($SETUP_SCRIPT not found)." >&2; exit 2; }

quota_hint() {
  cat >&2 <<EOF

The command failed. If the error mentions a quota (for example N2_CPUS or SSD_TOTAL_GB in $REGION),
request more at https://console.cloud.google.com/iam-admin/quotas?project=${PROJECT_ID}
or choose a smaller MACHINE_TYPE / DATA_DISK_GB.
EOF
}
trap 'quota_hint' ERR

# 1. Static external IP -------------------------------------------------------
say "Static IP mdat-ip ($REGION)"
if gc compute addresses describe mdat-ip --region "$REGION" >/dev/null 2>&1; then
  skip "mdat-ip exists"
else
  gc compute addresses create mdat-ip --region "$REGION" >/dev/null
  done_ "mdat-ip reserved"
fi
IP="$(gc compute addresses describe mdat-ip --region "$REGION" --format='value(address)')"

# 2. Firewall rules ------------------------------------------------------------
say "Firewall rules"
ensure_rule() {
  local name="$1"; shift
  if gc compute firewall-rules describe "$name" >/dev/null 2>&1; then
    skip "$name exists"
  else
    gc compute firewall-rules create "$name" --network "$NETWORK" --direction INGRESS "$@" >/dev/null
    done_ "$name created"
  fi
}
ensure_rule mdat-allow-web --allow tcp:80,tcp:443 --target-tags mdat-web --source-ranges 0.0.0.0/0
ensure_rule mdat-allow-iap-ssh --allow tcp:22 --target-tags mdat-web --source-ranges 35.235.240.0/20
if [ -n "$TEMPORAL_WORKER_CIDRS" ]; then
  if gc compute firewall-rules describe mdat-allow-temporal-workers >/dev/null 2>&1; then
    # Re-run with the complete list to add or remove a worker address.
    gc compute firewall-rules update mdat-allow-temporal-workers --source-ranges "$TEMPORAL_WORKER_CIDRS" >/dev/null
    done_ "mdat-allow-temporal-workers now allows tcp:7233 from $TEMPORAL_WORKER_CIDRS only"
  else
    ensure_rule mdat-allow-temporal-workers --allow tcp:7233 --target-tags mdat-web --source-ranges "$TEMPORAL_WORKER_CIDRS"
  fi
fi

# 3. Snapshot policy -----------------------------------------------------------
say "Snapshot policy mdat-daily"
if gc compute resource-policies describe mdat-daily --region "$REGION" >/dev/null 2>&1; then
  skip "mdat-daily exists"
else
  gc compute resource-policies create snapshot-schedule mdat-daily --region "$REGION" \
    --daily-schedule --start-time 02:00 --max-retention-days 14 \
    --on-source-disk-delete keep-auto-snapshots >/dev/null
  done_ "mdat-daily created (02:00 UTC, kept 14 days)"
fi

# 4. Data disk -----------------------------------------------------------------
say "Data disk mdat-data (${DATA_DISK_GB} GB pd-ssd)"
if gc compute disks describe mdat-data --zone "$ZONE" >/dev/null 2>&1; then
  skip "mdat-data exists${FROM_SNAPSHOT:+ (not recreated from $FROM_SNAPSHOT: delete or rename it first)}"
else
  src=()
  [ -n "$FROM_SNAPSHOT" ] && src=(--source-snapshot "$FROM_SNAPSHOT")
  gc compute disks create mdat-data --zone "$ZONE" --type pd-ssd --size "${DATA_DISK_GB}GB" "${src[@]}" >/dev/null
  done_ "mdat-data created${FROM_SNAPSHOT:+ from snapshot $FROM_SNAPSHOT}"
fi
policies="$(gc compute disks describe mdat-data --zone "$ZONE" --format='value(resourcePolicies)')"
if [[ "$policies" == *mdat-daily* ]]; then
  skip "snapshot policy already attached"
else
  gc compute disks add-resource-policies mdat-data --zone "$ZONE" --resource-policies mdat-daily >/dev/null
  done_ "snapshot policy attached"
fi

# 5. The VM ----------------------------------------------------------------------
say "VM $VM_NAME ($MACHINE_TYPE, $ZONE)"
if gc compute instances describe "$VM_NAME" --zone "$ZONE" >/dev/null 2>&1; then
  skip "$VM_NAME exists"
else
  gc compute instances create "$VM_NAME" --zone "$ZONE" --machine-type "$MACHINE_TYPE" \
    --network "$NETWORK" \
    --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud \
    --boot-disk-size 50GB --boot-disk-type pd-balanced \
    --disk name=mdat-data,device-name=mdat-data,mode=rw,boot=no,auto-delete=no \
    --address mdat-ip --tags mdat-web \
    --service-account "$SA_EMAIL" --scopes cloud-platform \
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
    --metadata enable-oslogin=TRUE,block-project-ssh-keys=TRUE \
    --metadata-from-file startup-script="$SETUP_SCRIPT" \
    --maintenance-policy MIGRATE --restart-on-failure --deletion-protection >/dev/null
  done_ "$VM_NAME created"
fi
trap - ERR

# 6. Next steps ------------------------------------------------------------------
cat <<EOF

VM ready. External IP: ${IP}

1. Point a DNS A record for your PUBLIC_HOST at ${IP} (Caddy needs it for HTTPS).
2. Wait a few minutes for the startup script (Docker, Ops Agent, data disk), then log in:
     gcloud compute ssh ${VM_NAME} --zone ${ZONE} --tunnel-through-iap --project ${PROJECT_ID}
   Startup log on the VM: /var/log/mdat-setup.log
3. On the VM: sudo git clone <repo> /opt/mdat && cd /opt/mdat
              cp deploy/.env.example deploy/.env   # set PUBLIC_HOST and the values 01_bootstrap printed
              sudo bash deploy/gcp/deploy.sh
EOF
