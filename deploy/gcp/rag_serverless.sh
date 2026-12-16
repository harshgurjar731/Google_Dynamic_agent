#!/usr/bin/env bash
# Switches a project's Vertex AI RAG Engine to Serverless mode, for projects where Google
# refuses Spanner mode ("For new projects, due to capacity limitation, using Spanner mode
# with RAG Engine is restricted to only allowlisted projects ... Please switch to
# Serverless mode in us-central1").
#
# Run from a workstation, as a project owner, in the repository root:
#   PROJECT_ID=<id> bash deploy/gcp/rag_serverless.sh            # show the current mode
#   PROJECT_ID=<id> APPLY=true bash deploy/gcp/rag_serverless.sh # switch to Serverless
#
# Environment:
#   PROJECT_ID  (required) the project
#   LOCATION    (default us-central1) Serverless mode is offered in us-central1 only
#   APPLY       (default false) actually switch; without it the script only reads the mode
#
# Afterwards set RAG_LOCATION=us-central1 and RAG_VECTOR_DB=vertex_vector_search in the
# backend environment (or leave RAG_VECTOR_DB=auto) and restart the backend.
# The REST shape follows Google's "Switching between modes" page (checked 2026-12-16):
#   PATCH .../v1beta1/projects/P/locations/L/ragEngineConfig
#   {"ragManagedDbConfig": {"serverless": {}}}
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
LOCATION="${LOCATION:-us-central1}"
APPLY="${APPLY:-false}"

URL="https://${LOCATION}-aiplatform.googleapis.com/v1beta1/projects/${PROJECT_ID}/locations/${LOCATION}/ragEngineConfig"
TOKEN="$(gcloud auth print-access-token)"

echo "Current RAG Engine config for ${PROJECT_ID} (${LOCATION}):"
curl -sS -H "Authorization: Bearer ${TOKEN}" "${URL}"
echo

if [[ "${APPLY}" != "true" ]]; then
  echo "Nothing changed. Re-run with APPLY=true to switch to Serverless mode."
  exit 0
fi

echo "Switching to Serverless mode..."
curl -sS -X PATCH \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  "${URL}" \
  -d '{"ragManagedDbConfig": {"serverless": {}}}'
echo
echo "Requested. The switch runs as a long-running operation; re-run without APPLY to check."
