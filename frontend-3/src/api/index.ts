/**
 * The main API module: re-exports the types and holds the typed endpoint groups. The backend
 * route list is the source of truth. 200 bodies with `{error}` throw (`unwrap`).
 */
import { api, del, get, patch, post, postForm, put, unwrap } from "./client";
import type {
  AnnotationMap,
  AnnotationRow,
  BuilderCatalog,
  ClassificationResult,
  Concept,
  ConceptScheme,
  ConceptUsage,
  Connector,
  ConnectorTool,
  ExecutionDetail,
  ExecutionListResponse,
  ExecutionLogsResponse,
  ExecutionStep,
  ExtractionDraft,
  GraphSnapshot,
  GraphStatus,
  HealthResponse,
  InputDocumentUpload,
  InputSupport,
  Library,
  LibraryCard,
  LibraryDocument,
  OntologyGraph,
  OntologyOverview,
  PrerequisiteReport,
  RagDocument,
  RebuildActivityResult,
  ScriptResult,
  SearchResult,
  TierOption,
  TimelineTrace,
  Tool,
  ToolTestResult,
  TraceSummary,
  UploadResult,
  ValidationResult,
  WorkflowDefinition,
  WorkflowMetrics,
} from "@/types";
import type { ProcessKnowledgeRequest } from "./processes";

export * from "@/types";
export * from "./remoteServers";
export * from "./knowledge";
export * from "./processes";
export * from "./settings";
export * from "./observability";
export * from "./industry";
export * from "./databases";

const e = encodeURIComponent;

/** Reads a list out of either a bare array or `{[key]: [...]}`. */
export function listOf<T>(value: unknown, ...keys: string[]): T[] {
  if (Array.isArray(value)) return value as T[];
  if (value && typeof value === "object") {
    const obj = value as Record<string, unknown>;
    for (const k of [...keys, "items", "data"]) {
      const v = obj[k];
      if (Array.isArray(v)) return v as T[];
    }
  }
  return [];
}

// ── health ────────────────────────────────────────────────────────────

export const healthApi = {
  get: () => get<HealthResponse>("/health"),
};

// ── conversations, chat, orchestration ────────────────────────────────

export interface ConversationSummary {
  id: string;
  name?: string | null | undefined;
  agent_id?: string | null | undefined;
  model?: string | null | undefined;
  created_at?: string | undefined;
  updated_at?: string | undefined;
  [key: string]: unknown;
}

export interface ConversationEntry {
  id?: string | undefined;
  role?: string | undefined;
  type?: string | undefined;
  content?: unknown;
  created_at?: string | undefined;
  [key: string]: unknown;
}

export const conversationsApi = {
  list: () =>
    get<unknown>("/api/conversations").then((r) => listOf<ConversationSummary>(r, "conversations")),
  get: (id: string) => get<ConversationSummary>(`/api/conversations/${e(id)}`),
  history: (id: string) =>
    get<unknown>(`/api/conversations/${e(id)}/history`).then((r) =>
      listOf<ConversationEntry>(r, "entries", "messages", "history"),
    ),
  remove: (id: string) => del<{ deleted?: boolean }>(`/api/conversations/${e(id)}`),
};

export interface ChatMessageIn {
  role: "user" | "assistant" | "system" | "tool";
  content: string | Array<Record<string, unknown>>;
  name?: string | undefined;
  tool_call_id?: string | undefined;
}

export interface ChatCompletionBody {
  model?: string | null | undefined;
  messages: ChatMessageIn[];
  agent_id?: string | null | undefined;
  temperature?: number | null | undefined;
  top_p?: number | null | undefined;
  max_tokens?: number | null | undefined;
  stream?: boolean | undefined;
  random_seed?: number | null | undefined;
}

export interface ChatCompletionResponse {
  id?: string | undefined;
  model?: string | undefined;
  choices: Array<{
    index: number;
    message: { role: string; content: string | null };
    finish_reason?: string | null;
  }>;
  usage?: Record<string, number> | undefined;
  [key: string]: unknown;
}

export const chatApi = {
  completions: (body: ChatCompletionBody) =>
    post<ChatCompletionResponse>("/api/chat/completions", { ...body, stream: false }),
  streamUrl: "/api/chat/stream",
};

export interface OrchestrateBody {
  query: string;
  agent_id?: string | null | undefined;
  conversation_id?: string | null | undefined;
  cleanup_agent?: boolean | undefined;
  tier?: string | null | undefined;
  image_base64?: string | null | undefined;
  image_mime?: string | null | undefined;
  attachments?: Array<Record<string, unknown>> | null | undefined;
  process_knowledge?: ProcessKnowledgeRequest | null | undefined;
}

export const orchestratorApi = {
  run: (body: OrchestrateBody) => post<Record<string, unknown>>("/api/orchestrate", body),
  streamUrl: "/api/orchestrate/stream",
};

// ── uploads ───────────────────────────────────────────────────────────

export function uploadAttachment(
  file: File,
  onProgress?: (fraction: number) => void,
): Promise<UploadResult> {
  const form = new FormData();
  form.append("file", file);
  return postForm<UploadResult>("/api/uploads/file", form, onProgress);
}

export function uploadImage(file: File): Promise<{
  filename: string;
  content_type: string;
  size_bytes: number;
  image_base64: string;
  image_url: string;
  image_mime: string;
}> {
  const form = new FormData();
  form.append("file", file);
  return postForm("/api/uploads/image", form);
}

export const inputSupportApi = {
  get: (params: { model?: string; agent_id?: string; api?: "chat" | "conversations" } = {}) =>
    get<InputSupport>("/api/uploads/support", { params }),
};

// ── tools ─────────────────────────────────────────────────────────────

export interface ToolActionResult {
  status: string;
  tool_name?: string | undefined;
  message?: string | undefined;
  [key: string]: unknown;
}

/**
 * Tool Service records have numeric ids and `schema`; the backend's native and built-in entries
 * have string ids, `schema_json` and a `native`/`builtin` flag. One shape for the UI.
 */
export function normalizeTool(raw: unknown): Tool {
  const r = (raw ?? {}) as Record<string, unknown>;
  const schema = (r["schema"] ?? r["schema_json"] ?? r["parameters"]) as
    Record<string, unknown> | undefined;
  const source = r["native"] ? "native" : r["builtin"] ? "builtin" : "dynamic";
  return { ...(r as unknown as Tool), id: String(r["id"] ?? ""), schema: schema ?? {}, source };
}

export const toolsApi = {
  list: () =>
    get<unknown>("/api/tools").then((r) => listOf<unknown>(r, "tools").map(normalizeTool)),
  get: (id: string | number) => get<unknown>(`/api/tools/${e(String(id))}`).then(normalizeTool),
  pending: () =>
    get<unknown>("/api/tools/pending").then((r) => listOf<unknown>(r, "tools").map(normalizeTool)),
  synthesize: (task: string, purpose: "tool" | "activity" = "tool") =>
    post<Record<string, unknown>>("/api/tools/synthesize", { task, purpose }),
  approve: (id: string) => post<ToolActionResult>(`/api/tools/${e(id)}/approve`),
  reject: (id: string, reason?: string) =>
    post<ToolActionResult>(`/api/tools/${e(id)}/reject`, reason ? { reason } : {}),
  update: (
    id: string,
    body: { source_code?: string | null; description?: string | null; purpose?: string | null },
  ) => put<ToolActionResult>(`/api/tools/${e(id)}`, body),
  versions: (name: string) =>
    get<{ name: string; versions: unknown[]; count: number }>(
      `/api/tools/${e(name)}/versions`,
    ).then((r) => (r.versions ?? []).map(normalizeTool)),
  activate: (id: string) => post<ToolActionResult>(`/api/tools/${e(id)}/activate`),
  remove: (id: string) => del<ToolActionResult>(`/api/tools/${e(id)}`),
  delete: (id: string) => del<ToolActionResult>(`/api/tools/${e(id)}`),
  test: (
    id: string,
    body: { arguments?: unknown; example_index?: number | null; allow_side_effects?: boolean },
  ) => post<ToolTestResult>(`/api/tools/${e(id)}/test`, body),
  byHash: (hash: string) => get<Tool>(`/api/tools/by-hash/${e(hash)}`),
  publishMcp: (id: string, serverName: string) =>
    post<ToolActionResult>(`/api/tools/${e(id)}/publish-mcp`, { server_name: serverName }),
};

// ── MCP ───────────────────────────────────────────────────────────────

export interface McpServer {
  name: string;
  url: string;
  protocol?: string | undefined;
  description?: string | undefined;
  enabled?: boolean | undefined;
  healthy?: boolean | undefined;
  tools_count?: number | undefined;
  created_at?: string | null | undefined;
  /** Older shapes, normalised by components/mcp/servers.ts. */
  status?: string | undefined;
  connected?: boolean | undefined;
  tool_count?: number | undefined;
  last_error?: string | null | undefined;
  [key: string]: unknown;
}

export interface McpTool {
  name: string;
  description?: string | undefined;
  input_schema?: Record<string, unknown> | undefined;
  inputSchema?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

export const mcpApi = {
  servers: () => get<unknown>("/api/mcp/servers").then((r) => listOf<McpServer>(r, "servers")),
  addServer: (body: { name: string; url: string; protocol?: string; description?: string }) =>
    post<McpServer>("/api/mcp/servers", body),
  removeServer: (name: string) => del<Record<string, unknown>>(`/api/mcp/servers/${e(name)}`),
  disconnect: (name: string) =>
    post<Record<string, unknown>>(`/api/mcp/servers/${e(name)}/disconnect`),
  reconnect: (name: string) =>
    post<Record<string, unknown>>(`/api/mcp/servers/${e(name)}/reconnect`),
  tools: (name: string) =>
    get<unknown>(`/api/mcp/servers/${e(name)}/tools`).then((r) => listOf<McpTool>(r, "tools")),
  execute: (server: string, tool: string, args: Record<string, unknown>) =>
    post<Record<string, unknown>>(`/api/mcp/execute/${e(server)}/${e(tool)}`, { arguments: args }),
  healthCheck: () => post<{ servers: unknown }>("/api/mcp/health-check"),
};

// ── libraries ─────────────────────────────────────────────────────────

export const librariesApi = {
  list: () => get<unknown>("/api/libraries").then((r) => listOf<Library>(r, "libraries")),
  create: (body: { name: string; description?: string }) => post<Library>("/api/libraries", body),
  update: (id: string, body: { name?: string; description?: string }) =>
    put<Library>(`/api/libraries/${e(id)}`, body),
  remove: (id: string) => del<Record<string, unknown>>(`/api/libraries/${e(id)}`),
  documents: (id: string) =>
    get<unknown>(`/api/libraries/${e(id)}/documents`).then((r) =>
      listOf<LibraryDocument>(r, "documents"),
    ),
  upload: (id: string, file: File, onProgress?: (fraction: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    return postForm<LibraryDocument>(`/api/libraries/${e(id)}/documents`, form, onProgress);
  },
  addWebpage: (id: string, url: string) =>
    post<LibraryDocument>(`/api/libraries/${e(id)}/documents/webpage`, { url }),
  removeDocument: (id: string, docId: string) =>
    del<Record<string, unknown>>(`/api/libraries/${e(id)}/documents/${e(docId)}`),
};

// ── connectors ────────────────────────────────────────────────────────

export interface ConnectorCredential {
  name: string;
  is_default?: boolean | undefined;
  scope?: string | undefined;
  fields?: string[] | undefined;
  vault_fields?: Record<string, string> | undefined;
  created_at?: string | undefined;
  [key: string]: unknown;
}

export interface ConnectorInput {
  name: string;
  description?: string | undefined;
  server: string;
  icon_url?: string | null | undefined;
  system_prompt?: string | null | undefined;
  visibility?: "shared_org" | "shared_workspace" | "private" | undefined;
  headers?: Record<string, string> | null | undefined;
  auth_data?: { client_id: string; client_secret: string } | null | undefined;
}

export const connectorsApi = {
  list: (params: { page_size?: number; cursor?: string } = {}) =>
    get<unknown>("/api/connectors", { params }).then((r) => listOf<Connector>(r, "connectors")),
  create: (body: ConnectorInput) => post<Connector>("/api/connectors", body),
  get: (id: string) => get<Connector>(`/api/connectors/${e(id)}`),
  update: (
    id: string,
    body: {
      name?: string;
      description?: string;
      icon_url?: string | null;
      system_prompt?: string | null;
      connection_config?: Record<string, unknown>;
    },
  ) => patch<Connector>(`/api/connectors/${e(id)}`, body),
  remove: (id: string) => del<Record<string, unknown>>(`/api/connectors/${e(id)}`),
  tools: (id: string, credentialsName = "") =>
    get<unknown>(`/api/connectors/${e(id)}/tools`, {
      params: credentialsName ? { credentials_name: credentialsName } : {},
    }).then((r) => listOf<ConnectorTool>(r, "tools")),
  callTool: (
    id: string,
    tool: string,
    args: Record<string, unknown>,
    credentialsName?: string | null,
  ) =>
    post<{ result: unknown; output: unknown }>(`/api/connectors/${e(id)}/tools/${e(tool)}/call`, {
      arguments: args,
      ...(credentialsName ? { credentials_name: credentialsName } : {}),
    }),
  authentication: (id: string) =>
    get<{ methods: string[] }>(`/api/connectors/${e(id)}/authentication`),
  authUrl: (
    id: string,
    params: { credentials_name?: string; scope?: string; redirect_after?: string } = {},
  ) =>
    get<{ auth_url: string | null; ttl: number }>(`/api/connectors/${e(id)}/auth-url`, { params }),
  credentials: (id: string, scope = "") =>
    get<{ credentials: ConnectorCredential[]; scope: string; count: number }>(
      `/api/connectors/${e(id)}/credentials`,
      { params: scope ? { scope } : {} },
    ),
  saveCredentials: (
    id: string,
    body: {
      name?: string;
      credentials?: Record<string, string>;
      is_default?: boolean;
      vault_fields?: Record<string, string>;
    },
    scope = "",
  ) =>
    post<Record<string, unknown>>(`/api/connectors/${e(id)}/credentials`, body, {
      params: scope ? { scope } : {},
    }),
  deleteCredentials: (id: string, credentialsName = "", scope = "") =>
    del<{ deleted: boolean; count: number }>(`/api/connectors/${e(id)}/credentials`, {
      params: {
        ...(scope ? { scope } : {}),
        ...(credentialsName ? { credentials_name: credentialsName } : {}),
      },
    }),
  activation: (
    id: string,
    body: {
      active?: boolean;
      include?: string[] | null;
      exclude?: string[] | null;
      requires_confirmation?: string[] | null;
      skip_confirmation?: string[] | null;
    },
    scope = "",
  ) =>
    post<Record<string, unknown>>(`/api/connectors/${e(id)}/activation`, body, {
      params: scope ? { scope } : {},
    }),
};

// ── ontology ──────────────────────────────────────────────────────────

export interface OntologyGraphParams {
  kinds?: string;
  scheme?: string;
  root_concept?: string;
  subject_type?: string;
  search?: string;
  include_orphans?: boolean;
  hops?: number;
  include_processes?: boolean;
}

export interface ScopeGraph extends OntologyGraph {
  goal: string;
  scoped: boolean;
  domains?: string[] | undefined;
  counts?: Record<string, number> | undefined;
}

export const ontologyApi = {
  overview: () => get<OntologyOverview>("/api/ontology"),
  tiers: () => get<unknown>("/api/ontology/tiers").then((r) => listOf<TierOption>(r, "tiers")),
  schemes: () =>
    get<unknown>("/api/ontology/schemes").then((r) => listOf<ConceptScheme>(r, "schemes")),
  createScheme: (body: { id: string; label: string; description?: string }) =>
    post<ConceptScheme>("/api/ontology/schemes", body),
  updateScheme: (id: string, body: { label?: string; description?: string }) =>
    patch<ConceptScheme>(`/api/ontology/schemes/${e(id)}`, body),
  deleteScheme: (id: string, cascade = false) =>
    del<Record<string, unknown>>(`/api/ontology/schemes/${e(id)}`, { params: { cascade } }),
  concepts: (scheme = "") =>
    get<unknown>("/api/ontology/concepts", { params: scheme ? { scheme } : {} }).then((r) =>
      listOf<Concept>(r, "concepts"),
    ),
  createConcept: (body: {
    id: string;
    scheme_id: string;
    label: string;
    parent_id?: string | null;
    definition?: string;
    synonyms?: string[];
  }) => post<Concept>("/api/ontology/concepts", body),
  updateConcept: (
    id: string,
    body: {
      label?: string;
      parent_id?: string | null;
      definition?: string;
      synonyms?: string[];
      clear_parent?: boolean;
    },
  ) => patch<Concept>(`/api/ontology/concepts/${e(id)}`, body),
  deleteConcept: (id: string, cascade = false) =>
    del<Record<string, unknown>>(`/api/ontology/concepts/${e(id)}`, { params: { cascade } }),
  descendants: (id: string) =>
    get<{ concept_id: string; descendants: string[] }>(
      `/api/ontology/concepts/${e(id)}/descendants`,
    ).then((r) => r.descendants ?? []),
  usage: (id: string) => get<ConceptUsage>(`/api/ontology/concepts/${e(id)}/usage`),

  annotationsList: (
    params: {
      subject_type?: string;
      predicate?: string;
      concept_id?: string;
      source?: string;
      limit?: number;
    } = {},
  ) =>
    get<{ annotations: AnnotationRow[]; count: number }>("/api/ontology/annotations", {
      params,
    }).then((r) => r.annotations ?? []),
  annotations: (subjectType: string, subjectId: string) =>
    get<AnnotationMap | { annotations: AnnotationMap }>(
      `/api/ontology/annotations/${e(subjectType)}/${e(subjectId)}`,
    ).then((r) => {
      const wrapped = (r as { annotations?: unknown }).annotations;
      return wrapped && typeof wrapped === "object" && !Array.isArray(wrapped)
        ? (wrapped as AnnotationMap)
        : (r as AnnotationMap);
    }),
  // The API answers `{subject_type, annotations: {id: {predicate: [concept ids]}}}`; callers want
  // the inner map keyed by subject id (reading the envelope as that map matched nothing).
  bulkAnnotations: (subjectType: string, subjectIds: string[]) =>
    post<Record<string, AnnotationMap> | { annotations?: Record<string, AnnotationMap> }>(
      "/api/ontology/annotations/bulk",
      { subject_type: subjectType, subject_ids: subjectIds.map(String) },
    ).then((r) => {
      const wrapped = (r as { annotations?: unknown }).annotations;
      return (
        wrapped && typeof wrapped === "object" && !Array.isArray(wrapped) ? wrapped : r
      ) as Record<string, AnnotationMap>;
    }),
  setAnnotations: (body: {
    subject_type: string;
    subject_id: string;
    predicate: string;
    concept_ids: string[];
    source?: string;
  }) => put<Record<string, unknown>>("/api/ontology/annotations", body),
  addAnnotation: (body: {
    subject_type: string;
    subject_id: string;
    predicate: string;
    concept_id: string;
    source?: string;
  }) => post<Record<string, unknown>>("/api/ontology/annotations/one", body),
  deleteAnnotation: (params: {
    subject_type: string;
    subject_id: string;
    predicate: string;
    concept_id: string;
  }) => del<{ removed: boolean }>("/api/ontology/annotations/one", { params }),
  clearAnnotations: (subjectType: string, subjectId: string) =>
    del<{ removed: number }>(`/api/ontology/annotations/${e(subjectType)}/${e(subjectId)}`),
  graph: (params: OntologyGraphParams = {}) =>
    get<OntologyGraph>("/api/ontology/graph", { params }),
  scope: (goal: string) =>
    get<Record<string, unknown>>("/api/ontology/scope", { params: { goal } }),
  scopeGraph: (goal: string) => get<ScopeGraph>("/api/ontology/scope/graph", { params: { goal } }),
  classify: (body: {
    name: string;
    description?: string;
    instructions?: string;
    subject_kind?: string;
    subject_type?: string | null;
    subject_id?: string | null;
  }) =>
    post<{
      classified: boolean;
      result?: ClassificationResult;
      written?: number;
      detail?: string;
    }>("/api/ontology/classify", body),
  /** Attaches the knowledge tool to every agent with libraries. */
  attachKnowledgeTool: () => post<Record<string, unknown>>("/api/rag/agents/sync"),
};

// ── workflows ─────────────────────────────────────────────────────────

export interface DeploymentSetupField {
  key: string;
  label?: string | undefined;
  help?: string | undefined;
  secret?: boolean | undefined;
  required?: boolean | undefined;
  default?: string | null | undefined;
  group?: "worker" | "tool" | "connector" | "database" | undefined;
  in_vault?: boolean | undefined;
}

export interface DeploymentManifest {
  workflow_name: string;
  description?: string | undefined;
  agents: Array<{
    source_agent_id?: string | null;
    name: string;
    model?: string | null;
    description?: string;
    tier?: string | null;
    [key: string]: unknown;
  }>;
  native_tools: string[];
  dynamic_tools: Array<{
    name: string;
    version?: string | null;
    purpose?: string | null;
    secrets?: string[];
    requirements?: string[];
    [key: string]: unknown;
  }>;
  connectors: Array<{
    connector_id: string;
    connector_name: string;
    auth?: string;
    used_by?: string[];
    env_keys?: string[];
    [key: string]: unknown;
  }>;
  uses_knowledge_graph?: boolean | undefined;
  graph_library_ids?: string[] | undefined;
  uses_sql_tools?: boolean | undefined;
  databases?:
    | Array<{
        name: string;
        label?: string;
        engine?: string;
        engine_label?: string;
        secret_name?: string;
        used_by?: string[];
        [key: string]: unknown;
      }>
    | undefined;
  setup: DeploymentSetupField[];
  generated_at?: string | null | undefined;
}

export interface WorkflowListItem extends WorkflowDefinition {
  step_count?: number | undefined;
  last_run?: { status: string; start_time?: string } | null | undefined;
}

export interface WireArgumentsResult {
  arguments: Record<string, unknown>;
  /** Per argument: where the value comes from (input, step output, literal). */
  sources: Record<string, string>;
  notes: Record<string, string>;
  /** Required arguments nothing could fill. */
  missing: string[];
  issues: string[];
}

export interface DeploymentPackageBody {
  env?: Record<string, string>;
  sql?: { mode?: "container" | "external"; url?: string | null; seed_sql?: string | null } | null;
  use_vault?: boolean;
}

function filenameFrom(disposition: string | undefined): string | null {
  if (!disposition) return null;
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
  return m?.[1] ? decodeURIComponent(m[1]) : null;
}

export const workflowsApi = {
  list: (includeArchived = false) =>
    get<unknown>("/api/workflows", { params: { include_archived: includeArchived } }).then((r) =>
      listOf<WorkflowListItem>(r, "workflows"),
    ),
  get: (name: string) => get<WorkflowDefinition>(`/api/workflows/${e(name)}`),
  create: (definition: WorkflowDefinition) =>
    post<{ workflow_name: string; message: string; [key: string]: unknown }>("/api/workflows", {
      definition,
    }),
  update: (name: string, definition: WorkflowDefinition) =>
    put<{ workflow_name: string; message: string; [key: string]: unknown }>(
      `/api/workflows/${e(name)}`,
      { definition },
    ),
  validate: (definition: WorkflowDefinition) =>
    post<ValidationResult>("/api/workflows/validate", { definition }),
  plan: (goal: string, processKnowledge?: Record<string, unknown> | null) =>
    post<Record<string, unknown>>(
      "/api/workflows/plan",
      processKnowledge ? { goal, process_knowledge: processKnowledge } : { goal },
    ),
  prerequisites: (name: string) =>
    get<PrerequisiteReport>(`/api/workflows/${e(name)}/prerequisites`),
  rebuildActivity: (name: string, stepId: string) =>
    post<RebuildActivityResult>(`/api/workflows/${e(name)}/steps/${e(stepId)}/rebuild-activity`),
  scriptPreview: (definition: WorkflowDefinition) =>
    post<ScriptResult>("/api/workflows/script/preview", { definition }),
  fixFanOuts: (definition: WorkflowDefinition) =>
    post<{ definition: WorkflowDefinition; changes: string[] }>("/api/workflows/fix-fan-outs", {
      definition,
    }),
  /** Proposes arguments for one activity step; the caller applies them. */
  wireArguments: (definition: WorkflowDefinition, stepId: string) =>
    post<WireArgumentsResult>("/api/workflows/wire-arguments", {
      definition,
      step_id: stepId,
    }),
  script: (name: string) => get<ScriptResult>(`/api/workflows/${e(name)}/script`),
  register: (name: string, waitSeconds?: number) =>
    post<Record<string, unknown>>(`/api/workflows/${e(name)}/register`, undefined, {
      params: waitSeconds !== undefined ? { wait_seconds: waitSeconds } : {},
    }),
  publish: (name: string) => post<Record<string, unknown>>(`/api/workflows/${e(name)}/publish`),
  exportWorkflow: (name: string) =>
    post<Record<string, unknown>>(`/api/workflows/${e(name)}/export`),
  getDeploymentManifest: (name: string) =>
    get<DeploymentManifest>(`/api/workflows/${e(name)}/deployment/manifest`),
  /** A URL builder, not a request: downloads go through the browser. */
  deploymentPackageUrl: (name: string) => `/api/workflows/${e(name)}/deployment/package`,
  buildDeploymentPackage: (name: string, body: DeploymentPackageBody) =>
    api
      .post<Blob>(`/api/workflows/${e(name)}/deployment/package`, body, { responseType: "blob" })
      .then((r) => ({
        blob: r.data,
        filename:
          filenameFrom(r.headers["content-disposition"] as string | undefined) ??
          `${name}-deployment.zip`,
      })),
  /** Resolves only after the RAG library has read the document, so it can take a long time. */
  uploadInputDocument: (
    name: string,
    field: string,
    file: File,
    onProgress?: (fraction: number) => void,
  ) => {
    const form = new FormData();
    form.append("file", file);
    return postForm<InputDocumentUpload>(
      `/api/workflows/${e(name)}/inputs/${e(field)}/documents`,
      form,
      onProgress,
    );
  },
  deleteInputDocument: (name: string, field: string, documentId: string) =>
    del<Record<string, unknown>>(
      `/api/workflows/${e(name)}/inputs/${e(field)}/documents/${e(documentId)}`,
    ),
  builderCatalog: () => get<BuilderCatalog>("/api/workflows/builder/catalog"),
  archive: (name: string) =>
    put<{ workflow_name: string; archived: boolean }>(`/api/workflows/${e(name)}/archive`),
  unarchive: (name: string) =>
    put<{ workflow_name: string; archived: boolean; warning?: string }>(
      `/api/workflows/${e(name)}/unarchive`,
    ),
  remove: (name: string) =>
    del<{ deleted: string; registry_archived: boolean }>(`/api/workflows/${e(name)}`),
  execute: (
    name: string,
    body: {
      input?: Record<string, unknown>;
      wait_for_result?: boolean;
      timeout_seconds?: number | null;
      execution_id?: string | null;
    },
  ) =>
    post<{
      execution_id: string;
      workflow_name: string;
      status: string;
      result?: unknown;
      [key: string]: unknown;
    }>(`/api/workflows/${e(name)}/execute`, body),
  executionsFor: (
    name: string,
    params: { status?: string; search?: string; page_size?: number; next_page_token?: string } = {},
  ) => get<ExecutionListResponse>(`/api/workflows/${e(name)}/executions`, { params }),
  metrics: (name: string, params: { start_time?: string; end_time?: string } = {}) =>
    get<WorkflowMetrics>(`/api/workflows/${e(name)}/metrics`, { params }),
};

// ── executions ────────────────────────────────────────────────────────

const X = "/api/workflows/executions";

export const executionsApi = {
  list: (
    params: {
      workflow_identifier?: string;
      status?: string;
      search?: string;
      user_id?: string;
      page_size?: number;
      next_page_token?: string;
    } = {},
  ) => get<ExecutionListResponse>(X, { params }),
  cancelMany: (ids: string[], reason?: string) =>
    post<Record<string, unknown>>(`${X}/cancel`, { execution_ids: ids, reason }),
  terminateMany: (ids: string[], reason?: string) =>
    post<Record<string, unknown>>(`${X}/terminate`, { execution_ids: ids, reason }),
  get: (id: string, withSteps = true) =>
    get<ExecutionDetail>(`${X}/${e(id)}`, { params: { with_steps: withSteps } }),
  steps: (id: string, includeInternal = false) =>
    get<{ execution_id: string; steps: ExecutionStep[]; count: number }>(`${X}/${e(id)}/steps`, {
      params: { include_internal: includeInternal },
    }).then((r) => r.steps ?? []),
  history: (id: string, decodePayloads = true) =>
    get<Record<string, unknown>>(`${X}/${e(id)}/history`, {
      params: { decode_payloads: decodePayloads },
    }),
  traceInfo: (id: string) => get<Record<string, unknown>>(`${X}/${e(id)}/trace/info`),
  traceSummary: (id: string) => get<TraceSummary>(`${X}/${e(id)}/trace/summary`),
  traceEvents: (
    id: string,
    params: { merge_same_id_events?: boolean; include_internal_events?: boolean } = {},
  ) =>
    get<{ execution_id: string; events: Array<Record<string, unknown>>; count: number }>(
      `${X}/${e(id)}/trace/events`,
      { params },
    ),
  traceOtel: (id: string) => get<Record<string, unknown>>(`${X}/${e(id)}/trace/otel`),
  logs: (id: string, params: { limit?: number; since?: number } = {}) =>
    get<
      Partial<ExecutionLogsResponse> & {
        logs?: ExecutionLogsResponse["lines"];
        next_seq?: number;
        source?: string;
      }
    >(`${X}/${e(id)}/logs`, { params }),
  streamUrl: (id: string) => `${X}/${e(id)}/stream`,
  signal: (id: string, name: string, input?: unknown) =>
    post<Record<string, unknown>>(`${X}/${e(id)}/signals`, { name, input }),
  query: (id: string, name: string, input?: unknown) =>
    post<Record<string, unknown>>(`${X}/${e(id)}/queries`, { name, input }),
  update: (id: string, name: string, input?: unknown) =>
    post<Record<string, unknown>>(`${X}/${e(id)}/updates`, { name, input }),
  cancel: (id: string) => post<Record<string, unknown>>(`${X}/${e(id)}/cancel`),
  terminate: (id: string, reason?: string) =>
    post<Record<string, unknown>>(`${X}/${e(id)}/terminate`, reason ? { reason } : {}),
  reset: (
    id: string,
    body: {
      event_id: number;
      reason?: string | null;
      exclude_signals?: boolean;
      exclude_updates?: boolean;
    },
  ) => post<Record<string, unknown>>(`${X}/${e(id)}/reset`, body),
};

// ── RAG ───────────────────────────────────────────────────────────────

export interface RagOverview {
  libraries: LibraryCard[];
  graph: GraphStatus;
  totals: { entities: number; relations: number; documents: number };
  entity_types: string[];
  [key: string]: unknown;
}

/** `/api/rag/graph/query`. */
export interface CypherResult {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  nodes: Array<{
    id: string;
    element_id?: string;
    labels: string[];
    props: Record<string, unknown>;
  }>;
  edges: Array<{
    id: string;
    element_id?: string;
    source: string;
    target: string;
    type: string;
    props: Record<string, unknown>;
  }>;
  row_count: number;
  counts: Record<string, number>;
  truncated: boolean;
  execution_time_ms?: number | undefined;
}

export interface LibraryOntology {
  entity_types?: unknown;
  predicates?: unknown;
  prompt?: string | null | undefined;
  summary?: string | null | undefined;
  approved?: unknown;
  draft?: Record<string, unknown> | null | undefined;
  [key: string]: unknown;
}

const R = "/api/rag";

export const ragApi = {
  status: () => get<{ graph: GraphStatus; [key: string]: unknown }>(`${R}/status`),
  overview: () => get<RagOverview>(`${R}/overview`),
  documents: (libraryId: string) =>
    get<{ documents: RagDocument[]; rules?: string | null }>(
      `${R}/libraries/${e(libraryId)}/documents`,
    ),
  upload: (libraryId: string, file: File, onProgress?: (fraction: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    return postForm<RagDocument & { trace_id?: string }>(
      `${R}/libraries/${e(libraryId)}/documents`,
      form,
      onProgress,
    );
  },
  extract: (docId: string | number) =>
    post<{ document_id: string; status: string; trace_id: string }>(
      `${R}/documents/${e(String(docId))}/extract`,
      {},
    ),
  deleteDocument: (docId: string | number, dropFromLibrary = true) =>
    del<{ deleted: string; graph?: unknown }>(`${R}/documents/${e(String(docId))}`, {
      params: { drop_from_library: dropFromLibrary },
    }),
  rules: (libraryId: string) =>
    get<{ rules: string | null; [key: string]: unknown }>(`${R}/libraries/${e(libraryId)}/rules`),
  saveRules: (libraryId: string, rules: string | null) =>
    put<{ rules: string | null; [key: string]: unknown }>(`${R}/libraries/${e(libraryId)}/rules`, {
      rules,
    }),
  draft: (docId: string | number) =>
    get<{
      document: RagDocument;
      draft: ExtractionDraft | null;
      ontology?: unknown;
      entity_types: string[];
      predicates: string[];
    }>(`${R}/documents/${e(String(docId))}/draft`),
  saveDraft: (docId: string | number, body: { entities: unknown[]; relations: unknown[] }) =>
    put<{ draft: ExtractionDraft; dropped_relations: number }>(
      `${R}/documents/${e(String(docId))}/draft`,
      body,
    ),
  commit: (docId: string | number) =>
    post<Record<string, unknown>>(`${R}/documents/${e(String(docId))}/commit`),
  graph: (params: { library_id?: string; document_id?: number; limit?: number } = {}) =>
    get<GraphSnapshot>(`${R}/graph`, { params }),
  query: (body: { query?: string; params?: Record<string, unknown>; limit?: number }) =>
    post<CypherResult>(`${R}/graph/query`, body),
  queryCypher: (query: string, params: Record<string, unknown> = {}, limit = 100) =>
    post<CypherResult>(`${R}/graph/query`, { query, params, limit }),
  search: (body: {
    query: string;
    library_ids?: string[];
    domains?: string[];
    hops?: number;
    limit?: number;
    optimize?: boolean;
  }) => post<SearchResult>(`${R}/search`, body),
  optimizer: () => get<Record<string, unknown>>(`${R}/optimizer`),
  ensureOptimizer: (reset = false) =>
    post<Record<string, unknown>>(`${R}/optimizer/ensure`, undefined, { params: { reset } }),
  optimizerPreview: (query: string) =>
    post<Record<string, unknown>>(`${R}/optimizer/preview`, { query }),
  timelines: (params: { subject?: string; scope?: string; limit?: number } = {}) =>
    get<unknown>(`${R}/timeline`, { params }).then((r) =>
      listOf<TimelineTrace>(r, "timelines", "traces"),
    ),
  timeline: (traceId: string) => get<TimelineTrace>(`${R}/timeline/${e(traceId)}`),
  timelineStreamUrl: (traceId: string) => `${R}/timeline/${e(traceId)}/stream`,
  ontology: (libraryId: string) => get<LibraryOntology>(`${R}/libraries/${e(libraryId)}/ontology`),
  proposeOntology: (libraryId: string) =>
    post<LibraryOntology>(`${R}/libraries/${e(libraryId)}/ontology/propose`),
  approveOntology: (libraryId: string) =>
    post<{ approved: unknown; stale_documents?: number; draft?: unknown }>(
      `${R}/libraries/${e(libraryId)}/ontology/approve`,
    ),
  deleteOntologyDraft: (libraryId: string) =>
    del<{ discarded: boolean }>(`${R}/libraries/${e(libraryId)}/ontology/draft`),
  updateOntology: (
    libraryId: string,
    body: {
      entity_types?: unknown;
      predicates?: unknown;
      prompt?: string | null;
      summary?: string | null;
    },
  ) => put<LibraryOntology>(`${R}/libraries/${e(libraryId)}/ontology`, body),
  domains: (libraryId: string) =>
    get<{ domains: string[]; [key: string]: unknown }>(`${R}/libraries/${e(libraryId)}/domains`),
  setDomains: (libraryId: string, domains: string[]) =>
    put<{ domains: string[] }>(`${R}/libraries/${e(libraryId)}/domains`, { domains }),
  classifyDomains: (libraryId: string) =>
    post<{ domains: string[] }>(`${R}/libraries/${e(libraryId)}/domains/classify`),
  unifiedGraph: (
    params: {
      library_id?: string;
      document_id?: string;
      entity_limit?: number;
      include_documents?: boolean;
    } = {},
  ) => get<GraphSnapshot>(`${R}/graph/unified`, { params }),
  syncTaxonomy: () => post<Record<string, unknown>>(`${R}/graph/sync-taxonomy`),
  syncAgents: () => post<Record<string, unknown>>(`${R}/agents/sync`),
};

export { agentsApi } from "./agents";
export type { AgentInput } from "./agents";
export { runsApi, eventsUrl } from "./runs";
export type {
  BackgroundRun,
  RunKind,
  RunStatus,
  PrerequisiteItem,
  PrerequisiteAnswer,
} from "./runs";
export { rulesApi } from "./rules";
export { revisionsApi } from "./revisions";
export { vaultApi } from "./vault";
export { safetyApi } from "./safety";
export { authApi, adminApi, statusApi } from "./auth";
export { api, del, get, patch, post, put, unwrap };
