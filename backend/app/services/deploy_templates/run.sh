#!/usr/bin/env sh
# Run a packaged workflow's worker without Docker (needs python3 3.12+ on PATH).
set -e
cd "$(dirname "$0")"

if [ ! -f .env ]; then
  cp .env.template .env
  echo "Created .env — set GOOGLE_SA_JSON_B64 (and TEMPORAL_ADDRESS) in it, then run: sh run.sh"
  exit 1
fi

set -a
. ./.env
set +a

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
. .venv/bin/activate
pip install --quiet -r backend/requirements.txt -r backend/requirements-tools.txt

(cd backend && python bootstrap_deploy.py)

WORKFLOWS_DIR="$(cd generated_workflows && pwd)"
export WORKFLOWS_DIR
cd backend
exec python -m app.services.workflow_worker
