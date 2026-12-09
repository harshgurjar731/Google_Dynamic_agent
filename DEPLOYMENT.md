# Deployment

The platform runs from the same code locally and on Google Cloud.

| | Local development | Production (Google Compute Engine) |
|---|---|---|
| Frontend | `npm run dev` in `frontend-3/` (Vite, port 8080, proxies `/api` to :8000) | `frontend` container (Nitro Node server, port 3000) behind Caddy |
| Backend | `uvicorn app.main:app --reload --port 8000` in `backend/` | `backend` container (uid 10001), data in `/srv/mdat/data` |
| Tool Service | `docker compose up -d` in `tool-service/` (port 9000) | `tool-service` container, not published |
| Neo4j, PostgreSQL, Temporal | root `docker-compose.yml` | same images in `deploy/docker-compose.yml`, bound to 127.0.0.1 |
| Routing | Vite dev proxy | Caddy: automatic HTTPS on `PUBLIC_HOST`, `/api/internal/*` answers 404 |
| Google credentials | `gcloud auth application-default login` (or a key file) | the VM's attached service account `mdat-runtime` (no key) |
| Configuration | `backend/.env`, `tool-service/.env` | `deploy/.env` (secrets filled from Secret Manager by `deploy.sh`, or kept in the file with `SECRETS_SOURCE=env` for testing) |

## Production

Follow **[deploy/gcp/README.md](deploy/gcp/README.md)**: bootstrap the project
(`01_bootstrap_project.sh`), create the VM (`02_create_vm.sh`), then on the VM fill
`deploy/.env` and run `deploy/gcp/deploy.sh`. It covers backups and restore,
updating, remote workflow workers (mTLS), the consoles over IAP and troubleshooting.

The design behind it (machine sizing, disks, the compose stack, health checks,
logging, backups and disaster recovery) is in
`replication/08_google_cloud/05_vm_deployment.md`; service accounts, roles and
secrets are in `replication/08_google_cloud/06_identity_and_secrets.md`.

## Files

| Path | What it is |
|---|---|
| `deploy/docker-compose.yml` | The production stack: proxy, frontend, backend, tool-service, neo4j, postgres, temporal, temporal-ui |
| `deploy/Caddyfile` | Reverse proxy and HTTPS |
| `deploy/.env.example` | Production settings template |
| `deploy/gcp/01_bootstrap_project.sh` | APIs, service account and roles, bucket, Document AI processors, secrets |
| `deploy/gcp/02_create_vm.sh` | Static IP, firewall rules, snapshot policy, data disk, VM |
| `deploy/gcp/03_vm_setup.sh` | VM startup script: Docker, Ops Agent, data disk, folders |
| `deploy/gcp/deploy.sh` | Build, pre-flight check, start, health checks, systemd units |
| `deploy/gcp/backup.sh`, `restore.sh`, `mdat-backup.*` | Nightly logical backup to Cloud Storage and restore |
| `deploy/gcp/mdat.service` | Starts the stack at boot |
| `deploy/gcp/temporal/` | Temporal dynamic config and the worker-certificate script |
| `docker-compose.yml` | Local Neo4j, PostgreSQL, Temporal and Temporal UI |
| `backend/scripts/verify_google_setup.py` | Pre-flight check of project, credentials, APIs, models, bucket, processors and Temporal |
