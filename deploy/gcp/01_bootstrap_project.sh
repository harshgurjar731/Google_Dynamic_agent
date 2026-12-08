#!/usr/bin/env bash
# One-time, idempotent preparation of a Google Cloud project for the platform:
# APIs, the runtime service account and its roles, the bucket, the Document AI
# processors, the deployment secrets and (optionally) a Model Armor template.
#
# Run from a workstation, as a project owner, in the repository root:
#   PROJECT_ID=<id> REGION=us-central1 bash deploy/gcp/01_bootstrap_project.sh
#
# Environment:
#   PROJECT_ID        (required) the project to prepare
#   REGION            (default us-central1) bucket and Model Armor location
#   DOCAI_LOCATION    (default us) Document AI multi-region
#   WITH_MODEL_ARMOR  (default true) create the `mdat-default` template
#
# Every step checks first and prints what it did or skipped, so a second run
# changes nothing. Secret VALUES are never printed - only secret names.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-us-central1}"
DOCAI_LOCATION="${DOCAI_LOCATION:-us}"
WITH_MODEL_ARMOR="${WITH_MODEL_ARMOR:-true}"

SA_NAME="mdat-runtime"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
BUCKET="gs://${PROJECT_ID}-mdat"
MA_TEMPLATE="mdat-default"

# Project-level roles of the runtime service account (08_google_cloud/06).
# Role names checked against the Google Cloud IAM docs on 2026-12-02.
PROJECT_ROLES=(
  roles/aiplatform.user
  roles/documentai.apiUser
  roles/speech.client
  roles/modelarmor.user
  roles/cloudtrace.agent
  roles/telemetry.tracesWriter
  roles/cloudtrace.user
  roles/logging.logWriter
  roles/logging.viewer
  roles/monitoring.metricWriter
  roles/serviceusage.serviceUsageConsumer
)

REQUIRED_APIS=(
  aiplatform.googleapis.com documentai.googleapis.com speech.googleapis.com
  storage.googleapis.com secretmanager.googleapis.com cloudtrace.googleapis.com
  logging.googleapis.com monitoring.googleapis.com iam.googleapis.com
  iamcredentials.googleapis.com cloudresourcemanager.googleapis.com
  compute.googleapis.com iap.googleapis.com serviceusage.googleapis.com
)
# Newer services: optional at run time, so a failure only warns.
OPTIONAL_APIS=(modelarmor.googleapis.com telemetry.googleapis.com)

SECRETS=(
  mdat-vault-master-keys
  mdat-remote-server-secret-key
  mdat-neo4j-password
  mdat-postgres-password
  mdat-internal-api-token
  mdat-admin-initial-password
)

say()  { printf '==> %s\n' "$*"; }
done_() { printf '    done: %s\n' "$*"; }
skip() { printf '    skip: %s\n' "$*"; }
warn() { printf '    WARNING: %s\n' "$*" >&2; }

need() { command -v "$1" >/dev/null 2>&1 || { echo "ERROR: '$1' is required" >&2; exit 1; }; }
need gcloud
need curl
need python3
need openssl

# ---------------------------------------------------------------------------
# 0. Pre-flight: authenticated, billing on
# ---------------------------------------------------------------------------
say "Pre-flight checks"
ACCOUNT="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -n1)"
if [[ -z "$ACCOUNT" ]]; then
  echo "ERROR: gcloud is not authenticated. Run: gcloud auth login" >&2
  exit 1
fi
done_ "gcloud authenticated"
BILLING="$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)' 2>/dev/null || true)"
if [[ "$BILLING" != "True" ]]; then
  echo "ERROR: billing is not enabled on project $PROJECT_ID (or it cannot be read)." >&2
  exit 1
fi
done_ "billing enabled"

# ---------------------------------------------------------------------------
# 1. Project
# ---------------------------------------------------------------------------
say "Selecting project $PROJECT_ID"
gcloud config set project "$PROJECT_ID" >/dev/null
done_ "gcloud config project = $PROJECT_ID"

# ---------------------------------------------------------------------------
# 2. APIs
# ---------------------------------------------------------------------------
say "Enabling APIs"
gcloud services enable "${REQUIRED_APIS[@]}" --project "$PROJECT_ID"
done_ "required APIs enabled"
for api in "${OPTIONAL_APIS[@]}"; do
  if gcloud services enable "$api" --project "$PROJECT_ID" >/dev/null 2>&1; then
    done_ "$api enabled"
  else
    warn "could not enable $api (optional at run time) - continuing"
  fi
done

# ---------------------------------------------------------------------------
# 3. Service account
# ---------------------------------------------------------------------------
say "Service account $SA_EMAIL"
if gcloud iam service-accounts describe "$SA_EMAIL" --project "$PROJECT_ID" >/dev/null 2>&1; then
  skip "service account exists"
else
  gcloud iam service-accounts create "$SA_NAME" --display-name "MDAT runtime" --project "$PROJECT_ID" >/dev/null
  done_ "service account created"
fi

# ---------------------------------------------------------------------------
# 4. Project-level roles (add-iam-policy-binding is idempotent)
# ---------------------------------------------------------------------------
say "Granting project roles"
for role in "${PROJECT_ROLES[@]}"; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member "serviceAccount:$SA_EMAIL" --role "$role" --condition None >/dev/null
  done_ "$role"
done

# ---------------------------------------------------------------------------
# 5. Bucket
# ---------------------------------------------------------------------------
say "Bucket $BUCKET"
if gcloud storage buckets describe "$BUCKET" >/dev/null 2>&1; then
  skip "bucket exists"
else
  gcloud storage buckets create "$BUCKET" --project "$PROJECT_ID" --location "$REGION" \
    --uniform-bucket-level-access --public-access-prevention >/dev/null
  done_ "bucket created"
fi
gcloud storage buckets update "$BUCKET" --versioning >/dev/null
done_ "versioning on"

LIFECYCLE_FILE="$(mktemp)"
trap 'rm -f "$LIFECYCLE_FILE"' EXIT
cat >"$LIFECYCLE_FILE" <<'JSON'
{
  "rule": [
    {"action": {"type": "Delete"},
     "condition": {"isLive": false, "daysSinceNoncurrentTime": 30}},
    {"action": {"type": "SetStorageClass", "storageClass": "NEARLINE"},
     "condition": {"age": 30, "matchesPrefix": ["backups/"]}}
  ]
}
JSON
gcloud storage buckets update "$BUCKET" --lifecycle-file="$LIFECYCLE_FILE" >/dev/null
done_ "lifecycle: delete non-current after 30 days; backups/ -> NEARLINE after 30 days"

gcloud storage buckets add-iam-policy-binding "$BUCKET" \
  --member "serviceAccount:$SA_EMAIL" --role roles/storage.objectAdmin >/dev/null
done_ "roles/storage.objectAdmin on the bucket"

# ---------------------------------------------------------------------------
# 6. Document AI processors
# ---------------------------------------------------------------------------
say "Document AI processors ($DOCAI_LOCATION)"
DOCAI_URL="https://${DOCAI_LOCATION}-documentai.googleapis.com/v1/projects/${PROJECT_ID}/locations/${DOCAI_LOCATION}/processors"
TOKEN="$(gcloud auth print-access-token)"

# Prints the id of the processor with this display name, or nothing.
processor_id() {
  curl -fsS -H "Authorization: Bearer $TOKEN" "$DOCAI_URL" | python3 -c '
import json, sys
name = sys.argv[1]
for p in json.load(sys.stdin).get("processors", []):
    if p.get("displayName") == name:
        print(p["name"].rsplit("/", 1)[-1]); break
' "$1"
}

ensure_processor() {  # <type> <display name>
  local id
  id="$(processor_id "$2")"
  if [[ -n "$id" ]]; then
    skip "$2 exists ($id)" >&2
  else
    id="$(curl -fsS -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
      "$DOCAI_URL" -d "{\"type\":\"$1\",\"displayName\":\"$2\"}" \
      | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"].rsplit("/",1)[-1])')"
    done_ "$2 created ($id)" >&2
  fi
  printf '%s' "$id"
}
LAYOUT_ID="$(ensure_processor LAYOUT_PARSER_PROCESSOR mdat-layout)"
OCR_ID="$(ensure_processor OCR_PROCESSOR mdat-ocr)"

# ---------------------------------------------------------------------------
# 7. Secrets (values generated here, piped on stdin, never printed)
# ---------------------------------------------------------------------------
gen_secret() {
  case "$1" in
    mdat-vault-master-keys|mdat-remote-server-secret-key)
      python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode(), end="")' ;;
    mdat-neo4j-password|mdat-postgres-password)
      openssl rand -hex 16 | tr -d '\n' ;;
    mdat-internal-api-token)
      openssl rand -base64 36 | tr '+/' '-_' | tr -d '\n' ;;
    mdat-admin-initial-password)
      # 20 characters with lower, upper, digit and symbol classes.
      python3 - <<'PY'
import secrets, string
classes = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!#%+-.=?@_"]
alphabet = "".join(classes)
while True:
    pw = "".join(secrets.choice(alphabet) for _ in range(20))
    if all(any(c in cls for c in pw) for cls in classes):
        print(pw, end="")
        break
PY
      ;;
  esac
}

say "Secret Manager secrets"
for name in "${SECRETS[@]}"; do
  if gcloud secrets describe "$name" --project "$PROJECT_ID" >/dev/null 2>&1; then
    skip "secret $name exists"
  else
    gcloud secrets create "$name" --replication-policy automatic --project "$PROJECT_ID" >/dev/null
    done_ "secret $name created"
  fi
  versions="$(gcloud secrets versions list "$name" --project "$PROJECT_ID" --format='value(name)' --limit=1 2>/dev/null || true)"
  if [[ -n "$versions" ]]; then
    skip "secret $name already has a version"
  else
    gen_secret "$name" | gcloud secrets versions add "$name" --data-file=- --project "$PROJECT_ID" >/dev/null
    done_ "secret $name: first version added"
  fi
  gcloud secrets add-iam-policy-binding "$name" --project "$PROJECT_ID" \
    --member "serviceAccount:$SA_EMAIL" --role roles/secretmanager.secretAccessor >/dev/null
done

# ---------------------------------------------------------------------------
# 8. Model Armor template (optional)
# ---------------------------------------------------------------------------
MA_NAME=""
if [[ "$WITH_MODEL_ARMOR" == "true" ]]; then
  say "Model Armor template $MA_TEMPLATE ($REGION)"
  # Model Armor is served from regional endpoints; override for these calls only.
  export CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR="https://modelarmor.${REGION}.rep.googleapis.com/"
  if gcloud model-armor templates describe "$MA_TEMPLATE" --location "$REGION" --project "$PROJECT_ID" >/dev/null 2>&1; then
    skip "template exists"
    MA_NAME="projects/${PROJECT_ID}/locations/${REGION}/templates/${MA_TEMPLATE}"
  elif gcloud model-armor templates create "$MA_TEMPLATE" --location "$REGION" --project "$PROJECT_ID" \
      --pi-and-jailbreak-filter-settings-enforcement=enabled \
      --pi-and-jailbreak-filter-settings-confidence-level=medium-and-above \
      --basic-config-filter-enforcement=enabled \
      --rai-settings-filters='[{"filterType":"HATE_SPEECH","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"DANGEROUS","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"HARASSMENT","confidenceLevel":"MEDIUM_AND_ABOVE"},{"filterType":"SEXUALLY_EXPLICIT","confidenceLevel":"MEDIUM_AND_ABOVE"}]' \
      >/dev/null; then
    done_ "template created"
    MA_NAME="projects/${PROJECT_ID}/locations/${REGION}/templates/${MA_TEMPLATE}"
  else
    warn "could not create the Model Armor template (optional) - continuing"
  fi
  unset CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR
else
  say "Model Armor: skipped (WITH_MODEL_ARMOR=$WITH_MODEL_ARMOR)"
fi

# ---------------------------------------------------------------------------
# 9. Summary - paste into deploy/.env
# ---------------------------------------------------------------------------
cat <<EOF

Bootstrap complete. Values for deploy/.env:

  GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
  GOOGLE_CLOUD_LOCATION=${REGION}
  GCS_BUCKET=${PROJECT_ID}-mdat
  DOCAI_LOCATION=${DOCAI_LOCATION}
  DOCAI_LAYOUT_PROCESSOR_ID=${LAYOUT_ID}
  DOCAI_OCR_PROCESSOR_ID=${OCR_ID}
  MODEL_ARMOR_TEMPLATE=${MA_NAME}

Service account: ${SA_EMAIL}
Secrets (values stay in Secret Manager): ${SECRETS[*]}
Next: deploy/gcp/02_create_vm.sh
EOF
