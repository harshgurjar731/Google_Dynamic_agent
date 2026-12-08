# Dynamic Agentic Workflow Composer

Turn a natural-language goal into working, governed AI building blocks on Google
Cloud: agents, Python tools, workflow activities and multi-step workflows. Layered
planning pipelines design the agent or workflow, write and sandbox-test any missing
code, check it against the organisation's rules, process knowledge and credentials,
and register it, ready to run, refine, review and deploy.

## Architecture

| Component | Folder | Stack | Port |
|---|---|---|---|
| Frontend | `frontend-3/` | TypeScript, React 19, TanStack Start, Tailwind, shadcn/ui | 8080 (dev), 3000 (prod) |
| Backend API | `backend/` | Python 3.12, FastAPI, SQLAlchemy (SQLite), `google-genai`, `temporalio` | 8000 |
| Tool Service | `tool-service/` | Python 3.11, FastAPI; writes and sandbox-tests generated code | 9000 |
| Workflow engine | root `docker-compose.yml` | Self-hosted Temporal on PostgreSQL; the backend supervises the worker | 7233 |
| Graph store | root `docker-compose.yml` | Neo4j 5 (graph RAG over document libraries) | 7474, 7687 |

Google Cloud services: Gemini on Vertex AI (all models), Vertex AI RAG Engine
(document libraries), Document AI and Speech-to-Text (reading files and audio),
Model Armor (guardrails), Cloud Storage, Cloud Trace and Cloud Logging. A workspace
is a Google Cloud project reached with its service-account credentials; the platform
itself uses Application Default Credentials.

## Getting started (local development)

### Prerequisites

- Python 3.12 (backend), Docker with the compose plugin (Tool Service and infrastructure), Node.js 22 with bun or npm (frontend).
- The `gcloud` CLI and a Google Cloud project with billing and the APIs enabled.
  `deploy/gcp/01_bootstrap_project.sh` enables them and creates the bucket, the
  Document AI processors and the service account; or enable at least
  `aiplatform`, `storage` and `documentai` by hand.
- Application Default Credentials for local development:

  ```bash
  gcloud auth application-default login
  gcloud auth application-default set-quota-project <project-id>
  ```

### 1. Infrastructure

```bash
export NEO4J_AUTH=neo4j/<password> POSTGRES_PASSWORD=<password>
docker compose up -d neo4j postgres temporal temporal-ui
```

### 2. Tool Service

```bash
cd tool-service
cp .env.example .env          # GOOGLE_CLOUD_PROJECT, INTERNAL_API_TOKEN (same as the backend)
docker compose up -d --build  # http://localhost:9000/health
```

Inside Docker the Tool Service has no `gcloud` login: mount a key file read-only as
shown in `tool-service/docker-compose.yml` for local use (never in production).

### 3. Backend

```bash
cd backend
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env    # GOOGLE_CLOUD_PROJECT, GCS_BUCKET, DOCAI_*_PROCESSOR_ID,
                        # NEO4J_PASSWORD, ADMIN_EMAIL / ADMIN_INITIAL_PASSWORD, INTERNAL_API_TOKEN
python scripts/verify_google_setup.py --platform   # proves project, credentials, APIs and models
uvicorn app.main:app --reload --port 8000
```

The first start creates the platform admin from `ADMIN_EMAIL` /
`ADMIN_INITIAL_PASSWORD` (changed at the first sign-in). Set
`WORKFLOW_WORKER_ENABLED=true` to let the backend run the Temporal worker for
published workflows.

### 4. Frontend

```bash
cd frontend-3
bun install        # or: npm install
bun run dev        # or: npm run dev; http://localhost:8080 (proxies /api, /health and /uploads to the backend)
```

Sign in at `/admin/login` with the admin account, create a workspace (a project's
service-account key), invite users, then sign in at `/login`.

## Deploying

One Compute Engine VM runs the whole stack with Docker Compose behind Caddy
(automatic HTTPS). See **[DEPLOYMENT.md](DEPLOYMENT.md)** and
**[deploy/gcp/README.md](deploy/gcp/README.md)**.

## Documentation

- `replication/`: the full rebuild documentation (architecture, every file,
  configuration, the Google Cloud design in `replication/08_google_cloud/`).
- `api_documentation.md`: the endpoint list; the running services' `/docs` are the authority.
- `test_assets/`: sample process documents, recommendations, guidance and industry
  knowledge packs with run inputs, and a smoke test.

## License

MIT, see [LICENSE](LICENSE).
