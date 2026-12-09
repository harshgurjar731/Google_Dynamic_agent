# Deploying on a Google Compute Engine VM

The short, copy-paste version of `replication/08_google_cloud/05_vm_deployment.md`.
The whole platform (Caddy, frontend, backend, Tool Service, Neo4j, PostgreSQL,
Temporal and its UI) runs with Docker Compose on **one VM**; Gemini, RAG Engine,
Document AI, Speech-to-Text, Model Armor, Cloud Storage, Cloud Trace and Cloud
Logging are called with the VM's attached service account.

> **No service-account key is needed on the VM.** Containers reach the metadata
> server, so Application Default Credentials of the attached service account
> (`mdat-runtime@<PROJECT>.iam.gserviceaccount.com`) work in every container.
> A key file is supported only if you prefer it (see 08_google_cloud/06).

## Machine

| Use | Machine type | vCPU / RAM | Notes |
|---|---|---|---|
| Production | `n2-standard-8` in `us-central1-a` | 8 / 32 GB | Peaks around 17–19 GB under concurrent builds |
| Demo / one team | `n2-standard-4` | 4 / 16 GB | Set `NEO4J_HEAP=1500m`, `NEO4J_PAGECACHE=1g`, `TOOL_SERVICE_MEM_LIMIT=2g`, `SYNTHESIS_WORKERS=2` |

Disks: boot `pd-balanced` 50 GB; data `pd-ssd` 200 GB mounted at `/srv/mdat`
(all state, snapshotted daily at 02:00 UTC, kept 14 days).

## Prerequisites

- The `gcloud` CLI, authenticated as a **project owner** (`gcloud auth login`).
- A project with billing enabled.
- A domain name for HTTPS; you will point an A record (`PUBLIC_HOST`) at the VM's static IP.
- Run every command below from the repository root.

## 1. Bootstrap the project

```bash
PROJECT_ID=<id> REGION=us-central1 bash deploy/gcp/01_bootstrap_project.sh
```

Enables the APIs, creates the `mdat-runtime` service account and its roles, the
bucket `gs://<PROJECT_ID>-mdat`, the Document AI processors (`mdat-layout`,
`mdat-ocr`), the Secret Manager secrets and the optional Model Armor template
`mdat-default`. It is idempotent; the summary at the end prints the values for
`deploy/.env` (processor ids, bucket, template). Options: `DOCAI_LOCATION` (default
`us`), `WITH_MODEL_ARMOR=false`.

## 2. Create the VM

```bash
PROJECT_ID=<id> ZONE=us-central1-a MACHINE_TYPE=n2-standard-8 bash deploy/gcp/02_create_vm.sh
```

Reserves the static IP `mdat-ip`, creates the firewall rules (80/443 public, SSH
only from IAP), the snapshot policy `mdat-daily`, the data disk and the VM
`mdat-vm` with the startup script `deploy/gcp/03_vm_setup.sh`. Then point your DNS
A record `PUBLIC_HOST` at the static IP.

## 3. Configure and deploy

```bash
# First login (IAP; there is no public SSH)
gcloud compute ssh mdat-vm --zone us-central1-a --tunnel-through-iap

# On the VM
sudo git clone <repo> /opt/mdat && cd /opt/mdat
cp deploy/.env.example deploy/.env
#   set PUBLIC_HOST, GOOGLE_CLOUD_PROJECT, GCS_BUCKET, DOCAI_LAYOUT_PROCESSOR_ID,
#   DOCAI_OCR_PROCESSOR_ID, ADMIN_EMAIL and optionally MODEL_ARMOR_TEMPLATE.
#   Leave every secret blank - deploy.sh fills them from Secret Manager
#   (or, for testing without Secret Manager access, SECRETS_SOURCE=env: see below).
sudo bash deploy/gcp/deploy.sh
```

`deploy.sh` pulls the secrets into `deploy/.env` (mode 0600, never committed),
runs the pre-flight check `backend/scripts/verify_google_setup.py --platform`,
builds and starts the stack, waits for `/health` and Temporal, and prints the URL.
Sign in at `https://PUBLIC_HOST/admin/login` with `ADMIN_EMAIL` and the initial
password from the `mdat-admin-initial-password` secret:

```bash
gcloud secrets versions access latest --secret mdat-admin-initial-password
```

### Secrets kept in deploy/.env (testing)

When the VM's service account cannot read Secret Manager yet, set
`SECRETS_SOURCE=env` in `deploy/.env` and run `deploy.sh`: the six secrets stay in
`deploy/.env` only (blank ones are generated once, later runs keep them) and the
initial admin password is read with `sudo grep '^ADMIN_INITIAL_PASSWORD=' deploy/.env`.
Keep a copy of `deploy/.env` somewhere safe: `VAULT_MASTER_KEYS` is the only way to
read the vault, and a rebuilt VM needs the same Neo4j and PostgreSQL passwords.

To switch to Secret Manager later, first upload the values the stack already uses
(as a project owner, from the repository root on the VM), then set
`SECRETS_SOURCE=secret-manager` and run `deploy.sh`:

```bash
for pair in VAULT_MASTER_KEYS:mdat-vault-master-keys REMOTE_SERVER_SECRET_KEY:mdat-remote-server-secret-key             NEO4J_PASSWORD:mdat-neo4j-password POSTGRES_PASSWORD:mdat-postgres-password             INTERNAL_API_TOKEN:mdat-internal-api-token ADMIN_INITIAL_PASSWORD:mdat-admin-initial-password; do
  sudo grep "^${pair%%:*}=" deploy/.env | cut -d= -f2- | tr -d "'
"     | gcloud secrets versions add "${pair#*:}" --data-file=- --project <PROJECT_ID>
done
```

In secret-manager mode `deploy.sh` refuses to replace a `deploy/.env` value that
differs from Secret Manager (it would lock the stack out of the vault and the
databases); `SECRETS_OVERWRITE=true` in `deploy/.env` overrides that.

## 4. Backups and restore

```bash
sudo systemctl enable --now mdat-backup.timer     # nightly at 01:30 UTC
sudo bash deploy/gcp/backup.sh                    # run one now
sudo bash deploy/gcp/restore.sh <YYYY-MM-DD>      # restore a night's backup
```

Backups go to `gs://<bucket>/backups/<date>/`: SQLite online backups of the backend
and Tool Service databases, `pg_dump` of both Temporal databases, the Tool Service
`dynamic_tools` tarball (with its settings and MCP registry), the compiled
`generated_workflows`, the runtime settings and model catalog, a `MANIFEST.txt` and a
`COMPLETE` marker (`restore.sh` refuses a backup without it). Neo4j is covered by the
daily data-disk snapshots only. `restore.sh` asks you to type the date, keeps the files
it replaces in `/srv/mdat/backups/pre-restore-<timestamp>/` and waits for the backend
to be healthy. A failed nightly run fails `mdat-backup.service`: alert on it with a
log-based alert on `mdat-backup` in Cloud Logging.
Disaster recovery: `02_create_vm.sh --from-snapshot <name>`, or a fresh VM plus
`restore.sh <date>`; secrets stay in Secret Manager.

## 5. Updating

```bash
cd /opt/mdat && git pull && sudo bash deploy/gcp/deploy.sh
```

Rebuilds the images and keeps all data. To scale up: stop the VM,
`gcloud compute instances set-machine-type mdat-vm --zone us-central1-a --machine-type n2-standard-16`, start it.

## Remote workflow workers (optional)

A workflow package deployed to another server (Remote servers in the app, or
`backend/scripts/brev_deploy.py`) runs its own worker that connects back to this
Temporal over mutual TLS:

```bash
sudo bash deploy/gcp/temporal/issue-worker-cert.sh worker-eu1   # CA + server cert once, then the worker cert
# prints TEMPORAL_TLS_CERT / TEMPORAL_TLS_KEY / TEMPORAL_TLS_CA for the package's .env (send securely)
sudo sed -i 's/^TEMPORAL_EXPOSE_TLS=.*/TEMPORAL_EXPOSE_TLS=true/' deploy/.env
sudo bash deploy/gcp/deploy.sh                                   # frontend now requires client certificates, port 7233 published
# from your workstation: open 7233 for the workers only (the complete list; re-running replaces it)
PROJECT_ID=<id> TEMPORAL_WORKER_CIDRS=203.0.113.7/32 bash deploy/gcp/02_create_vm.sh
```

Set `DEPLOYMENT_NAME` to the worker's task queue and `WORKFLOW_WORKER_ENABLED=false`
when the remote worker should take the runs. Without `TEMPORAL_EXPOSE_TLS=true`,
`deploy.sh` refuses to publish 7233 beyond 127.0.0.1. The CA key stays in
`/srv/mdat/secrets/temporal/` on the VM.

## Consoles (through IAP tunnels, never public)

```bash
# Temporal Web UI -> http://localhost:8233
gcloud compute ssh mdat-vm --zone us-central1-a --tunnel-through-iap -- -L 8233:localhost:8233
# Neo4j browser -> http://localhost:7474
gcloud compute ssh mdat-vm --zone us-central1-a --tunnel-through-iap -- -L 7474:localhost:7474 -L 7687:localhost:7687
```

Logs: Cloud Logging → "VM Instance" `mdat-vm`, label `container_name`; or
`docker compose -f deploy/docker-compose.yml logs -f backend` on the VM.
Traces: Cloud Console → Trace Explorer.

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Backend exits with "Google credentials are not available…" | No attached service account / `GOOGLE_CLOUD_PROJECT` unset | Check the VM's service account and `deploy/.env` |
| `403 … aiplatform.endpoints.predict` (or another `PERMISSION_DENIED`) | A role is missing on `mdat-runtime`, or the API is disabled | Re-run `01_bootstrap_project.sh`; `verify_google_setup.py --platform` names the missing role |
| `SERVICE_DISABLED` / "API has not been used in project" | API not enabled | `gcloud services enable <api>` (or re-run the bootstrap) |
| `temporal: connection refused` at start-up | PostgreSQL not healthy yet | Wait; `docker compose ps`; check `postgres` logs. Temporal retries |
| Workflows publish but never run | No worker polling the task queue | Admin → Health → worker; check `generated_workflows/.worker_status.json` |
| Neo4j restarts / OOM | Heap and page cache too large for the machine | Lower `NEO4J_HEAP` / `NEO4J_PAGECACHE` (see the machine table) |
| Caddy cannot get a certificate | DNS does not point at the static IP, or port 80 is blocked | Fix the A record; check firewall rule `mdat-allow-web` |
| OCR falls back to Gemini | Document AI processor ids missing or not reachable | Set `DOCAI_LAYOUT_PROCESSOR_ID` / `DOCAI_OCR_PROCESSOR_ID` from the bootstrap summary |

Full design: `replication/08_google_cloud/05_vm_deployment.md` (deployment) and
`06_identity_and_secrets.md` (service accounts, roles, secrets).
