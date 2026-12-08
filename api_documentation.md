# API reference

The endpoint list of the two HTTP services, generated from their OpenAPI schemas
(2026-12-08). The authority is always the running service: `GET /docs` (Swagger UI)
and `GET /openapi.json` on the backend (`:8000`) and the Tool Service (`:9000`), and
the route modules in `backend/app/routes/` and `tool-service/app/routes/`.

## Conventions

- **Backend base path `/api`.** Behind the production proxy (Caddy) the same paths are
  served on `https://<PUBLIC_HOST>/api/...`; `/health` answers on both.
- **Authentication:** a session cookie (`mdat_session` for users, `mdat_admin` for the
  admin console) set by `POST /api/auth/login` (`/api/admin/auth/login` for admins).
  Requests without a session get `401`; missing workspace permissions give `403` with
  the permissions needed. Workspace-scoped data follows the session's current
  workspace (`POST /api/auth/workspace`).
- **Internal routes** (`/api/internal/*`) are for the Tool Service only (header
  `X-Internal-Token` = `INTERNAL_API_TOKEN`); the proxy answers `404` for them.
- **Errors** are JSON `{"detail": ...}`; provider errors carry a `code` and a
  user-readable `message`. Long operations stream Server-Sent Events (chat, builds,
  runs, synthesis jobs).
- **The Tool Service** is not published by the production proxy: the backend calls it
  on the compose network (`TOOL_SERVICE_URL`). Its `/documents` files are served
  through the proxy after a session check.

## Backend (401 operations)

### admin

| Method | Path | Summary |
|---|---|---|
| GET | `/api/admin/admins` | List Admins |
| POST | `/api/admin/admins` | Create Admin |
| DELETE | `/api/admin/admins/{admin_id}` | Delete Admin |
| PATCH | `/api/admin/admins/{admin_id}` | Update Admin |
| POST | `/api/admin/admins/{admin_id}/link` | Admin Link |
| GET | `/api/admin/audit` | Audit |
| GET | `/api/admin/audit/{event_id}` | Audit Event |
| POST | `/api/admin/auth/login` | Login |
| POST | `/api/admin/auth/logout` | Logout |
| GET | `/api/admin/auth/me` | Me |
| POST | `/api/admin/auth/password` | Change Password |
| GET | `/api/admin/auth/sessions` | Sessions |
| DELETE | `/api/admin/auth/sessions/{public_id}` | Revoke Session |
| GET | `/api/admin/health` | Admin Health |
| GET | `/api/admin/logs` | Activity Logs |
| GET | `/api/admin/logs/{workspace_id}/traces/{trace_id}` | Activity Trace |
| GET | `/api/admin/overview` | Overview |
| GET | `/api/admin/permissions` | Permission List |
| GET | `/api/admin/roles` | List Roles |
| POST | `/api/admin/roles` | Create Role |
| DELETE | `/api/admin/roles/{role_id}` | Delete Role |
| GET | `/api/admin/roles/{role_id}` | Get Role |
| PATCH | `/api/admin/roles/{role_id}` | Update Role |
| GET | `/api/admin/users` | List Users |
| POST | `/api/admin/users` | Create User |
| DELETE | `/api/admin/users/{user_id}` | Delete User |
| GET | `/api/admin/users/{user_id}` | Get User |
| PATCH | `/api/admin/users/{user_id}` | Update User |
| POST | `/api/admin/users/{user_id}/disable` | Disable User |
| POST | `/api/admin/users/{user_id}/enable` | Enable User |
| POST | `/api/admin/users/{user_id}/link` | Issue Link |
| PUT | `/api/admin/users/{user_id}/memberships` | Set Memberships |
| POST | `/api/admin/users/{user_id}/sessions/revoke` | Revoke User Sessions |
| POST | `/api/admin/users/{user_id}/unlock` | Unlock User |
| GET | `/api/admin/workspaces` | List Workspaces |
| POST | `/api/admin/workspaces` | Create Workspace |
| POST | `/api/admin/workspaces/check-key` | Check Key |
| DELETE | `/api/admin/workspaces/{ws_id}` | Delete Workspace |
| GET | `/api/admin/workspaces/{ws_id}` | Get Workspace |
| PATCH | `/api/admin/workspaces/{ws_id}` | Update Workspace |
| POST | `/api/admin/workspaces/{ws_id}/check` | Recheck Workspace |
| GET | `/api/admin/workspaces/{ws_id}/members` | Workspace Members |
| POST | `/api/admin/workspaces/{ws_id}/rotate-key` | Rotate Key |

### agents

| Method | Path | Summary |
|---|---|---|
| GET | `/api/agents` | List Agents |
| POST | `/api/agents` | Create Agent |
| DELETE | `/api/agents/{agent_id}` | Delete Agent |
| GET | `/api/agents/{agent_id}` | Get Agent |
| PATCH | `/api/agents/{agent_id}` | Update Agent |

### auth

| Method | Path | Summary |
|---|---|---|
| GET | `/api/auth/check` | Check |
| GET | `/api/auth/links/{token}` | Link Info |
| POST | `/api/auth/links/{token}` | Accept Link |
| POST | `/api/auth/login` | Login |
| POST | `/api/auth/logout` | Logout |
| POST | `/api/auth/logout-all` | Logout All |
| POST | `/api/auth/password` | Change Password |
| GET | `/api/auth/policy` | Policy |
| PATCH | `/api/auth/profile` | Update Profile |
| GET | `/api/auth/session` | Session |
| GET | `/api/auth/sessions` | Sessions |
| DELETE | `/api/auth/sessions/{public_id}` | Revoke Session |
| POST | `/api/auth/workspace` | Switch Workspace |

### chat

| Method | Path | Summary |
|---|---|---|
| POST | `/api/chat/completions` | Chat Completions |
| POST | `/api/chat/stream` | Chat Stream |

### cleanup

| Method | Path | Summary |
|---|---|---|
| GET | `/api/settings/cleanup` | Cleanup Preview |
| POST | `/api/settings/cleanup` | Run Cleanup |

### connectors

| Method | Path | Summary |
|---|---|---|
| GET | `/api/connectors` | List Connectors |
| POST | `/api/connectors` | Create Connector |
| GET | `/api/connectors/oauth/callback` | Oauth Callback |
| DELETE | `/api/connectors/{connector_id}` | Delete Connector |
| GET | `/api/connectors/{connector_id}` | Get Connector |
| PATCH | `/api/connectors/{connector_id}` | Update Connector |
| POST | `/api/connectors/{connector_id}/activation` | Set Activation |
| GET | `/api/connectors/{connector_id}/auth-url` | Auth Url |
| GET | `/api/connectors/{connector_id}/authentication` | Auth Methods |
| DELETE | `/api/connectors/{connector_id}/credentials` | Delete Credentials |
| GET | `/api/connectors/{connector_id}/credentials` | List Credentials |
| POST | `/api/connectors/{connector_id}/credentials` | Set Credentials |
| GET | `/api/connectors/{connector_id}/tools` | List Tools |
| POST | `/api/connectors/{connector_id}/tools/{tool}/call` | Call Tool |

### conversations

| Method | Path | Summary |
|---|---|---|
| GET | `/api/conversations` | List Conversations |
| DELETE | `/api/conversations/{conversation_id}` | Delete Conversation |
| GET | `/api/conversations/{conversation_id}` | Get Conversation |
| GET | `/api/conversations/{conversation_id}/history` | Get Conversation History |

### databases

| Method | Path | Summary |
|---|---|---|
| GET | `/api/databases` | Overview |
| POST | `/api/databases` | Create |
| GET | `/api/databases/queries` | List Queries |
| DELETE | `/api/databases/queries/{name}` | Delete Query |
| PATCH | `/api/databases/queries/{name}` | Update Query |
| POST | `/api/databases/test` | Test Form |
| DELETE | `/api/databases/{ref}` | Delete Connection |
| GET | `/api/databases/{ref}` | Get Connection |
| PATCH | `/api/databases/{ref}` | Update Connection |
| POST | `/api/databases/{ref}/preview` | Preview |
| POST | `/api/databases/{ref}/test` | Retest |

### executions

| Method | Path | Summary |
|---|---|---|
| GET | `/api/workflows/executions` | List Executions |
| POST | `/api/workflows/executions/cancel` | Batch Cancel |
| POST | `/api/workflows/executions/terminate` | Batch Terminate |
| GET | `/api/workflows/executions/{execution_id}` | Get Execution |
| POST | `/api/workflows/executions/{execution_id}/cancel` | Cancel |
| GET | `/api/workflows/executions/{execution_id}/history` | Get History |
| GET | `/api/workflows/executions/{execution_id}/logs` | Get Logs |
| POST | `/api/workflows/executions/{execution_id}/queries` | Send Query |
| POST | `/api/workflows/executions/{execution_id}/reset` | Reset |
| POST | `/api/workflows/executions/{execution_id}/signals` | Send Signal |
| GET | `/api/workflows/executions/{execution_id}/steps` | Get Steps |
| GET | `/api/workflows/executions/{execution_id}/stream` | Stream |
| POST | `/api/workflows/executions/{execution_id}/terminate` | Terminate |
| GET | `/api/workflows/executions/{execution_id}/trace/events` | Trace Events |
| GET | `/api/workflows/executions/{execution_id}/trace/info` | Trace Info |
| GET | `/api/workflows/executions/{execution_id}/trace/otel` | Trace Otel |
| GET | `/api/workflows/executions/{execution_id}/trace/summary` | Trace Summary |
| POST | `/api/workflows/executions/{execution_id}/updates` | Send Update |
| GET | `/api/workflows/{name}/metrics` | Workflow Metrics |

### industry-knowledge

| Method | Path | Summary |
|---|---|---|
| GET | `/api/industry-knowledge/config` | Config |
| GET | `/api/industry-knowledge/items` | List Items |
| POST | `/api/industry-knowledge/items` | Create Item |
| POST | `/api/industry-knowledge/items/status` | Set Status |
| DELETE | `/api/industry-knowledge/items/{item_id}` | Delete Item |
| PUT | `/api/industry-knowledge/items/{item_id}` | Update Item |
| GET | `/api/industry-knowledge/items/{item_id}/usage` | Item Usage |
| POST | `/api/industry-knowledge/preview` | Preview |
| GET | `/api/industry-knowledge/sources` | List Sources |
| POST | `/api/industry-knowledge/sources` | Add Source |
| DELETE | `/api/industry-knowledge/sources/{source_id}` | Delete Source |
| POST | `/api/industry-knowledge/sources/{source_id}/distill` | Redistill |
| GET | `/api/industry-knowledge/template` | Template |
| GET | `/api/industry-knowledge/tree` | Tree |

### internal

| Method | Path | Summary |
|---|---|---|
| POST | `/api/internal/connectors` | Register Connector |

### knowledge

| Method | Path | Summary |
|---|---|---|
| GET | `/api/knowledge/counts` | Counts |
| POST | `/api/knowledge/embed` | Embed All |
| GET | `/api/knowledge/feedback` | Feedback |
| GET | `/api/knowledge/items` | List Items |
| POST | `/api/knowledge/items` | Create Item |
| POST | `/api/knowledge/items/status` | Set Status |
| DELETE | `/api/knowledge/items/{item_id}` | Delete Item |
| GET | `/api/knowledge/items/{item_id}` | Get Item |
| PUT | `/api/knowledge/items/{item_id}` | Update Item |
| POST | `/api/knowledge/retrieve` | Retrieve |
| GET | `/api/knowledge/sources` | List Sources |
| POST | `/api/knowledge/sources` | Add Source |
| DELETE | `/api/knowledge/sources/{source_id}` | Delete Source |
| POST | `/api/knowledge/sources/{source_id}/distill` | Redistill |
| GET | `/api/knowledge/vocabulary` | Vocabulary |
| POST | `/api/processes/recommendations/import` | Import Recommendations |
| POST | `/api/processes/recommendations/missing` | Missing Attributes |

### libraries

| Method | Path | Summary |
|---|---|---|
| GET | `/api/libraries` | List Libraries |
| POST | `/api/libraries` | Create Library |
| DELETE | `/api/libraries/{library_id}` | Delete Library |
| PUT | `/api/libraries/{library_id}` | Update Library |
| GET | `/api/libraries/{library_id}/documents` | List Documents |
| POST | `/api/libraries/{library_id}/documents` | Upload Document |
| POST | `/api/libraries/{library_id}/documents/webpage` | Upload Webpage |
| DELETE | `/api/libraries/{library_id}/documents/{document_id}` | Delete Document |

### observability

| Method | Path | Summary |
|---|---|---|
| GET | `/api/observability/executions/{execution_id}` | Execution Trace |
| GET | `/api/observability/rules` | Rules |
| GET | `/api/observability/status` | Status |
| GET | `/api/observability/traces` | Traces |
| GET | `/api/observability/traces/{trace_id}` | Get Trace |
| GET | `/api/observability/workflows` | Workflows |

### ontology

| Method | Path | Summary |
|---|---|---|
| GET | `/api/ontology` | Overview |
| GET | `/api/ontology/annotations` | Search Annotations |
| PUT | `/api/ontology/annotations` | Set Annotations |
| POST | `/api/ontology/annotations/bulk` | Bulk Annotations |
| DELETE | `/api/ontology/annotations/one` | Remove Annotation |
| POST | `/api/ontology/annotations/one` | Add Annotation |
| DELETE | `/api/ontology/annotations/{subject_type}/{subject_id}` | Forget Subject |
| GET | `/api/ontology/annotations/{subject_type}/{subject_id}` | Subject Annotations |
| POST | `/api/ontology/classify` | Classify |
| GET | `/api/ontology/concepts` | Concepts |
| POST | `/api/ontology/concepts` | Create Concept |
| DELETE | `/api/ontology/concepts/{concept_id}` | Delete Concept |
| PATCH | `/api/ontology/concepts/{concept_id}` | Update Concept |
| GET | `/api/ontology/concepts/{concept_id}/descendants` | Descendants |
| GET | `/api/ontology/concepts/{concept_id}/usage` | Concept Usage |
| GET | `/api/ontology/graph` | Graph |
| GET | `/api/ontology/schemes` | Schemes |
| POST | `/api/ontology/schemes` | Create Scheme |
| DELETE | `/api/ontology/schemes/{scheme_id}` | Delete Scheme |
| PATCH | `/api/ontology/schemes/{scheme_id}` | Update Scheme |
| GET | `/api/ontology/scope` | Scope |
| GET | `/api/ontology/scope/graph` | Scope Graph |
| GET | `/api/ontology/tiers` | Tiers |

### orchestrator

| Method | Path | Summary |
|---|---|---|
| POST | `/api/orchestrate` | Orchestrate |
| POST | `/api/orchestrate/stream` | Orchestrate Stream |

### other

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health Check |

### processes

| Method | Path | Summary |
|---|---|---|
| POST | `/api/processes/classify` | Classify |
| POST | `/api/processes/concepts` | Create Node |
| DELETE | `/api/processes/concepts/{cid}` | Delete Node |
| GET | `/api/processes/concepts/{cid}` | Get Node |
| PATCH | `/api/processes/concepts/{cid}` | Patch Node |
| POST | `/api/processes/concepts/{cid}/documents` | Upload To Concept |
| POST | `/api/processes/concepts/{cid}/documents/json` | Json To Concept |
| GET | `/api/processes/config` | Config |
| GET | `/api/processes/documents` | List Documents |
| POST | `/api/processes/documents` | Upload Unfiled |
| POST | `/api/processes/documents/json` | Json Unfiled |
| DELETE | `/api/processes/documents/{doc_id}` | Delete Document |
| GET | `/api/processes/documents/{doc_id}` | Get Document |
| PUT | `/api/processes/documents/{doc_id}` | Reupload |
| POST | `/api/processes/documents/{doc_id}/activate` | Activate |
| GET | `/api/processes/documents/{doc_id}/download` | Download Document |
| POST | `/api/processes/documents/{doc_id}/file` | File Document |
| POST | `/api/processes/draft` | Draft |
| POST | `/api/processes/fix` | Fix |
| GET | `/api/processes/industries` | Industries |
| GET | `/api/processes/resolve` | Resolve |
| GET | `/api/processes/templates` | List Templates |
| POST | `/api/processes/templates` | Create Template |
| GET | `/api/processes/templates/for/{cid}` | Template For |
| GET | `/api/processes/templates/for/{cid}/download` | Template For Download |
| POST | `/api/processes/templates/preview` | Preview Template |
| POST | `/api/processes/templates/scope/{cid}/clear` | Clear Scope |
| GET | `/api/processes/templates/scopes` | Template Scopes |
| DELETE | `/api/processes/templates/{template_id}` | Delete Template |
| GET | `/api/processes/templates/{template_id}` | Get Template |
| POST | `/api/processes/templates/{template_id}/default` | Make Default |
| GET | `/api/processes/templates/{template_id}/download` | Download Template |
| GET | `/api/processes/tree` | Tree |
| GET | `/api/processes/usage` | Usage |
| POST | `/api/processes/validate` | Validate |

### progress

| Method | Path | Summary |
|---|---|---|
| GET | `/api/ops/{op_id}/events` | Stream Op Events |

### rag

| Method | Path | Summary |
|---|---|---|
| POST | `/api/rag/agents/sync` | Sync Agents |
| DELETE | `/api/rag/documents/{doc_id}` | Delete Document |
| POST | `/api/rag/documents/{doc_id}/commit` | Commit |
| GET | `/api/rag/documents/{doc_id}/draft` | Get Draft |
| PUT | `/api/rag/documents/{doc_id}/draft` | Save Draft |
| POST | `/api/rag/documents/{doc_id}/extract` | Extract |
| GET | `/api/rag/graph` | Graph |
| POST | `/api/rag/graph/query` | Cypher |
| POST | `/api/rag/graph/sync-taxonomy` | Sync Taxonomy |
| GET | `/api/rag/graph/unified` | Unified |
| GET | `/api/rag/libraries/{lid}/documents` | Library Documents |
| POST | `/api/rag/libraries/{lid}/documents` | Upload Document |
| GET | `/api/rag/libraries/{lid}/domains` | Get Domains |
| PUT | `/api/rag/libraries/{lid}/domains` | Set Domains |
| POST | `/api/rag/libraries/{lid}/domains/classify` | Classify Domains |
| GET | `/api/rag/libraries/{lid}/ontology` | Get Ontology |
| PUT | `/api/rag/libraries/{lid}/ontology` | Save Ontology |
| POST | `/api/rag/libraries/{lid}/ontology/approve` | Approve Ontology |
| DELETE | `/api/rag/libraries/{lid}/ontology/draft` | Discard Ontology Draft |
| POST | `/api/rag/libraries/{lid}/ontology/propose` | Propose Ontology |
| GET | `/api/rag/libraries/{lid}/rules` | Get Rules |
| PUT | `/api/rag/libraries/{lid}/rules` | Set Rules |
| GET | `/api/rag/optimizer` | Optimizer Status |
| POST | `/api/rag/optimizer/ensure` | Optimizer Ensure |
| POST | `/api/rag/optimizer/preview` | Optimizer Preview |
| GET | `/api/rag/overview` | Overview |
| POST | `/api/rag/search` | Search |
| GET | `/api/rag/status` | Status |
| GET | `/api/rag/timeline` | Timeline List |
| GET | `/api/rag/timeline/{trace_id}` | Timeline Trace |
| GET | `/api/rag/timeline/{trace_id}/stream` | Timeline Stream |

### remote-servers

| Method | Path | Summary |
|---|---|---|
| GET | `/api/remote-servers` | List Servers |
| POST | `/api/remote-servers` | Create Server |
| GET | `/api/remote-servers/accounts` | Account List |
| GET | `/api/remote-servers/accounts/{provider}` | Account Status |
| POST | `/api/remote-servers/accounts/{provider}/login` | Account Login |
| POST | `/api/remote-servers/accounts/{provider}/logout` | Account Logout |
| POST | `/api/remote-servers/accounts/{provider}/org` | Account Org |
| POST | `/api/remote-servers/accounts/{provider}/start` | Account Start |
| POST | `/api/remote-servers/check` | Legacy Check |
| POST | `/api/remote-servers/check-all` | Check All |
| GET | `/api/remote-servers/deployments` | Recent Deployments |
| GET | `/api/remote-servers/deployments/{deployment_id}` | Get Deployment |
| POST | `/api/remote-servers/deployments/{deployment_id}/cancel` | Cancel Deployment |
| GET | `/api/remote-servers/providers` | Provider Catalog |
| POST | `/api/remote-servers/test` | Test Settings |
| DELETE | `/api/remote-servers/{server_id}` | Delete Server |
| GET | `/api/remote-servers/{server_id}` | Get Server |
| PUT | `/api/remote-servers/{server_id}` | Update Server |
| POST | `/api/remote-servers/{server_id}/build` | Build Stack |
| POST | `/api/remote-servers/{server_id}/check` | Check Server |
| POST | `/api/remote-servers/{server_id}/commands` | Run Command |
| POST | `/api/remote-servers/{server_id}/delete-workflow` | Delete Workflow |
| POST | `/api/remote-servers/{server_id}/deploy-workflow` | Deploy Workflow |
| GET | `/api/remote-servers/{server_id}/deployments` | Server Deployments |
| POST | `/api/remote-servers/{server_id}/provision` | Provision |
| GET | `/api/remote-servers/{server_id}/remote-workflows` | Remote Workflows |
| POST | `/api/remote-servers/{server_id}/run-workflow` | Run Workflow |
| POST | `/api/remote-servers/{server_id}/send-tool` | Send Tool |

### reviews

| Method | Path | Summary |
|---|---|---|
| GET | `/api/reviews` | List Reviews |
| GET | `/api/reviews/{review_id}` | Get Review |
| POST | `/api/reviews/{review_id}/decision` | Decide |

### rules

| Method | Path | Summary |
|---|---|---|
| GET | `/api/rules` | List Rules |
| POST | `/api/rules` | Create Rule |
| GET | `/api/rules/agents/{agent_id}` | Agent Rules |
| PUT | `/api/rules/agents/{agent_id}` | Set Agent Rules |
| GET | `/api/rules/agents/{agent_id}/activity` | Agent Activity |
| GET | `/api/rules/categories` | List Categories |
| POST | `/api/rules/categories` | Create Category |
| DELETE | `/api/rules/categories/{category_id}` | Delete Category |
| PATCH | `/api/rules/categories/{category_id}` | Update Category |
| GET | `/api/rules/events` | Events |
| POST | `/api/rules/suggest` | Suggest |
| GET | `/api/rules/types` | Rule Types |
| GET | `/api/rules/workflows/{name}` | Workflow Rules |
| DELETE | `/api/rules/{rule_id}` | Delete Rule |
| PATCH | `/api/rules/{rule_id}` | Update Rule |
| POST | `/api/rules/{rule_id}/restore` | Restore Rule |

### runs

| Method | Path | Summary |
|---|---|---|
| GET | `/api/runs` | List Runs |
| POST | `/api/runs/agent` | Start Agent |
| POST | `/api/runs/agent-evaluate` | Start Agent Evaluate |
| POST | `/api/runs/rebuild` | Start Rebuild |
| POST | `/api/runs/synthesis` | Start Synthesis |
| POST | `/api/runs/workflow-plan` | Start Workflow Plan |
| POST | `/api/runs/workflow-refine` | Start Workflow Refine |
| POST | `/api/runs/workflow-verify` | Start Workflow Verify |
| GET | `/api/runs/{run_id}` | Get Run |
| POST | `/api/runs/{run_id}/cancel` | Cancel Run |
| POST | `/api/runs/{run_id}/decisions/{decision_id}` | Answer Decision |
| POST | `/api/runs/{run_id}/decisions/{decision_id}/extend` | Extend Decision |
| GET | `/api/runs/{run_id}/events` | Run Events |
| GET | `/api/runs/{run_id}/report` | Run Report |

### safety

| Method | Path | Summary |
|---|---|---|
| GET | `/api/safety-rules` | List Rules |
| POST | `/api/safety-rules` | Create Rule |
| POST | `/api/safety-rules/turn-off` | Turn Off |
| DELETE | `/api/safety-rules/{rule_id}` | Delete Rule |
| PATCH | `/api/safety-rules/{rule_id}` | Update Rule |

### settings

| Method | Path | Summary |
|---|---|---|
| GET | `/api/settings` | Get Settings |
| PUT | `/api/settings` | Update Settings |
| GET | `/api/settings/models/catalog` | Models Catalog |
| POST | `/api/settings/models/refresh` | Refresh Models |
| POST | `/api/settings/models/review` | Review Models |
| GET | `/api/settings/public` | Public Config |
| POST | `/api/settings/reset` | Reset Settings |

### status

| Method | Path | Summary |
|---|---|---|
| GET | `/api/status` | System Status |

### tools

| Method | Path | Summary |
|---|---|---|
| POST | `/api/mcp/execute/{server}/{tool}` | Execute Mcp |
| POST | `/api/mcp/health-check` | Mcp Health |
| GET | `/api/mcp/servers` | Mcp Servers |
| POST | `/api/mcp/servers` | Register Mcp |
| DELETE | `/api/mcp/servers/{name}` | Delete Mcp |
| POST | `/api/mcp/servers/{name}/disconnect` | Disconnect Mcp |
| POST | `/api/mcp/servers/{name}/reconnect` | Reconnect Mcp |
| GET | `/api/mcp/servers/{name}/tools` | Mcp Server Tools |
| GET | `/api/tools` | List Tools |
| GET | `/api/tools/by-hash/{content_hash}` | Tool By Hash |
| GET | `/api/tools/pending` | Pending Tools |
| POST | `/api/tools/synthesize` | Synthesize |
| GET | `/api/tools/{name}/versions` | Tool Versions |
| DELETE | `/api/tools/{tool_id}` | Delete Tool |
| GET | `/api/tools/{tool_id}` | Get Tool |
| PUT | `/api/tools/{tool_id}` | Update Tool |
| POST | `/api/tools/{tool_id}/activate` | Activate |
| POST | `/api/tools/{tool_id}/approve` | Approve |
| POST | `/api/tools/{tool_id}/publish-mcp` | Publish Mcp |
| POST | `/api/tools/{tool_id}/reject` | Reject |
| POST | `/api/tools/{tool_id}/test` | Test Tool |

### uploads

| Method | Path | Summary |
|---|---|---|
| POST | `/api/uploads/file` | Upload File |
| POST | `/api/uploads/image` | Upload Image |
| GET | `/api/uploads/support` | Upload Support |

### vault

| Method | Path | Summary |
|---|---|---|
| GET | `/api/vault` | Overview |
| GET | `/api/vault/audit` | Audit |
| GET | `/api/vault/candidates` | Candidates |
| POST | `/api/vault/generate-key` | Generate Key |
| POST | `/api/vault/rotate-key` | Rotate Key |
| POST | `/api/vault/secrets` | Create Secret |
| DELETE | `/api/vault/secrets/{ref}` | Delete Secret |
| GET | `/api/vault/secrets/{ref}` | Get Secret |
| PATCH | `/api/vault/secrets/{ref}` | Update Secret |
| POST | `/api/vault/secrets/{ref}/reveal` | Reveal |
| POST | `/api/vault/secrets/{ref}/rollback` | Rollback |
| PUT | `/api/vault/secrets/{ref}/value` | Set Value |
| GET | `/api/vault/secrets/{ref}/versions` | Versions |
| GET | `/api/vault/status` | Status |
| GET | `/api/vault/tool-requirements` | Tool Requirements |

### workflow-deployment

| Method | Path | Summary |
|---|---|---|
| GET | `/api/workflows/{name}/deployment/manifest` | Deployment Manifest |
| GET | `/api/workflows/{name}/deployment/package` | Deployment Package |
| POST | `/api/workflows/{name}/deployment/package` | Deployment Package With Setup |

### workflow-revisions

| Method | Path | Summary |
|---|---|---|
| GET | `/api/workflows/{name}/revision-suggestions` | Revision Suggestions |
| GET | `/api/workflows/{name}/revisions` | List Revisions |
| POST | `/api/workflows/{name}/revisions` | Propose Revision |
| GET | `/api/workflows/{name}/revisions/{revision_id}` | Get Revision |
| POST | `/api/workflows/{name}/revisions/{revision_id}/apply` | Apply Revision |
| POST | `/api/workflows/{name}/revisions/{revision_id}/discard` | Discard Revision |
| POST | `/api/workflows/{name}/undo` | Undo |
| GET | `/api/workflows/{name}/versions` | List Versions |
| GET | `/api/workflows/{name}/versions/{version_no}` | Get Version |
| POST | `/api/workflows/{name}/versions/{version_no}/restore` | Restore Version |

### workflows

| Method | Path | Summary |
|---|---|---|
| GET | `/api/workflows` | List Workflows |
| POST | `/api/workflows` | Create Workflow |
| GET | `/api/workflows/builder/catalog` | Builder Catalog |
| POST | `/api/workflows/fix-fan-outs` | Fix Fan Outs |
| POST | `/api/workflows/plan` | Plan |
| POST | `/api/workflows/script/preview` | Script Preview |
| POST | `/api/workflows/validate` | Validate |
| POST | `/api/workflows/wire-arguments` | Wire Arguments |
| DELETE | `/api/workflows/{name}` | Delete Workflow |
| GET | `/api/workflows/{name}` | Get Workflow |
| PUT | `/api/workflows/{name}` | Update Workflow |
| PUT | `/api/workflows/{name}/archive` | Archive |
| POST | `/api/workflows/{name}/execute` | Execute |
| GET | `/api/workflows/{name}/executions` | Workflow Executions |
| POST | `/api/workflows/{name}/export` | Export |
| POST | `/api/workflows/{name}/inputs/{field}/documents` | Upload Input Document |
| DELETE | `/api/workflows/{name}/inputs/{field}/documents/{document_id}` | Remove Input Document |
| GET | `/api/workflows/{name}/prerequisites` | Prerequisites |
| POST | `/api/workflows/{name}/publish` | Publish |
| POST | `/api/workflows/{name}/register` | Register |
| GET | `/api/workflows/{name}/script` | Get Script |
| POST | `/api/workflows/{name}/steps/{step_id}/rebuild-activity` | Rebuild Activity |
| PUT | `/api/workflows/{name}/unarchive` | Unarchive |

## Tool Service (34 operations)

### execution

| Method | Path | Summary |
|---|---|---|
| POST | `/execute/{tool_name}` | Execute |

### management

| Method | Path | Summary |
|---|---|---|
| GET | `/admin/cleanup` | Cleanup Counts |
| POST | `/admin/cleanup` | Cleanup |
| GET | `/secrets/status` | Secrets Status |
| GET | `/tools` | List Tools |
| GET | `/tools/by-hash/{content_hash}` | Tool By Hash |
| POST | `/tools/import` | Import Tool Route |
| GET | `/tools/pending` | Pending Tools |
| GET | `/tools/{name}/versions` | Tool Versions |
| DELETE | `/tools/{tool_id}` | Delete |
| GET | `/tools/{tool_id}` | Get Tool |
| PUT | `/tools/{tool_id}` | Update |
| POST | `/tools/{tool_id}/activate` | Activate |
| POST | `/tools/{tool_id}/approve` | Approve |
| POST | `/tools/{tool_id}/publish-mcp` | Publish To Mcp |
| POST | `/tools/{tool_id}/reject` | Reject |

### mcp

| Method | Path | Summary |
|---|---|---|
| POST | `/mcp/execute/{server}/{tool}` | Execute Mcp Tool |
| POST | `/mcp/health-check` | Health Check |
| GET | `/mcp/servers` | List Servers |
| POST | `/mcp/servers` | Register Server |
| DELETE | `/mcp/servers/{name}` | Delete Server |
| POST | `/mcp/servers/{name}/disconnect` | Disconnect Server |
| POST | `/mcp/servers/{name}/reconnect` | Reconnect Server |
| GET | `/mcp/servers/{name}/tools` | Server Tools |

### other

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health Check |
| GET | `/metrics` | Metrics Endpoint |
| GET | `/models` | Model Routes |

### settings

| Method | Path | Summary |
|---|---|---|
| GET | `/settings` | Read Settings |
| PUT | `/settings` | Update Settings |
| POST | `/settings/reset` | Reset Settings |

### synthesis

| Method | Path | Summary |
|---|---|---|
| POST | `/synthesis/jobs` | Submit Job |
| GET | `/synthesis/jobs/{job_id}` | Get Job |
| GET | `/synthesis/jobs/{job_id}/events` | Job Events |
| POST | `/synthesize` | Synthesize |
