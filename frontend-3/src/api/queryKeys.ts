/**
 * The single table of TanStack Query keys. Invalidation is by prefix, so the
 * shapes matter:
 * - `remoteServerAccounts` sits outside "remote-servers": each fetch runs the provider's CLI.
 * - `cleanup` is not under "settings": its counts query Google Cloud and are slow.
 * - `publicConfig` and `modelCatalog` are under "settings" so saving settings refreshes every picker.
 * - Industry keys all sit under ["industry"], so one invalidation refreshes the page.
 */
export const QK = {
  // Agents and chat
  agents: () => ["agents"] as const,
  agentsPage: (page: number, pageSize: number, sort = "") =>
    ["agents", "page", page, pageSize, sort] as const,
  agent: (id: string) => ["agents", id] as const,
  conversations: () => ["conversations"] as const,
  conversation: (id: string) => ["conversations", id] as const,
  history: (id: string) => ["conversations", id, "history"] as const,

  // Workflows
  workflows: (includeArchived = false) => ["workflows", { includeArchived }] as const,
  workflow: (name: string) => ["workflow", name] as const,
  workflowScript: (name: string) => ["workflow", name, "script"] as const,
  workflowPrerequisites: (name: string) => ["workflow", name, "prerequisites"] as const,
  workflowRevisions: (name: string) => ["workflow", name, "revisions"] as const,
  workflowVersions: (name: string) => ["workflow", name, "versions"] as const,
  revisionSuggestions: (name: string) => ["workflow", name, "revision-suggestions"] as const,
  builderCatalog: () => ["workflows", "builder-catalog"] as const,
  executions: (filters: Record<string, unknown> = {}) => ["executions", filters] as const,
  execution: (id: string) => ["executions", "detail", id] as const,

  // Tools
  tools: () => ["tools"] as const,
  tool: (id: string) => ["tools", id] as const,
  toolVersions: (name: string) => ["tools", "versions", name] as const,
  pendingTools: () => ["tools", "pending"] as const,

  // Ontology
  ontology: () => ["ontology"] as const,
  ontologyTiers: () => ["ontology", "tiers"] as const,
  ontologyConcepts: (scheme = "") => ["ontology", "concepts", scheme] as const,
  ontologyGraph: (root = "") => ["ontology", "graph", root] as const,
  annotations: (subjectType: string, subjectId: string) =>
    ["ontology", "annotations", subjectType, subjectId] as const,
  ontologySchemes: () => ["ontology", "schemes"] as const,
  ontologyUsage: (conceptId: string) => ["ontology", "usage", conceptId] as const,
  annotationsList: (filters: Record<string, unknown> = {}) =>
    ["ontology", "annotations-list", filters] as const,
  scope: (goal: string) => ["ontology", "scope", goal] as const,
  scopeGraph: (goal: string) => ["ontology", "scope-graph", goal] as const,

  // Integrations
  connectors: () => ["connectors"] as const,
  connector: (id: string) => ["connectors", id] as const,
  connectorTools: (id: string, credentials = "") =>
    ["connectors", id, "tools", credentials] as const,
  connectorCredentials: (id: string, scope = "") =>
    ["connectors", id, "credentials", scope] as const,
  databases: () => ["databases"] as const,
  database: (ref: string) => ["databases", ref] as const,
  databaseQueries: (connection = "") => ["databases", "queries", connection] as const,
  mcpServers: () => ["mcp", "servers"] as const,
  mcpServerTools: (name: string) => ["mcp", "servers", name, "tools"] as const,

  // Remote servers
  remoteServers: () => ["remote-servers"] as const,
  remoteServer: (id: string) => ["remote-servers", id] as const,
  remoteServerProviders: () => ["remote-servers", "providers"] as const,
  remoteServerDeployments: (id: string) => ["remote-servers", id, "deployments"] as const,
  remoteServerWorkflows: (id: string) => ["remote-servers", id, "workflows"] as const,
  remoteServerAccounts: (provider = "") => ["remote-server-accounts", provider] as const,
  remoteDeployment: (serverId: string, deploymentId: string) =>
    ["remote-servers", serverId, "deployments", deploymentId] as const,
  workflowRemoteDeployments: (name: string) => ["remote-servers", "workflow", name] as const,

  // Health and settings
  health: () => ["health"] as const,
  settings: () => ["settings"] as const,
  cleanup: () => ["cleanup"] as const,
  publicConfig: () => ["settings", "public"] as const,
  modelCatalog: () => ["settings", "catalog"] as const,

  // Runs
  runs: (filters: Record<string, unknown> = {}) => ["runs", filters] as const,
  runHistory: (kind = "") => ["runs", "history", kind] as const,
  runReport: (id: string) => ["runs", "report", id] as const,

  // Libraries and RAG
  libraries: () => ["libraries"] as const,
  libraryDocs: (id: string) => ["libraries", id, "documents"] as const,
  rag: () => ["rag"] as const,
  ragOverview: () => ["rag", "overview"] as const,
  ragStatus: () => ["rag", "status"] as const,
  ragLibraryDocs: (libraryId: string) => ["rag", "library", libraryId, "documents"] as const,
  ragLibraryRules: (libraryId: string) => ["rag", "library", libraryId, "rules"] as const,
  ragDraft: (docId: string) => ["rag", "draft", docId] as const,
  ragGraph: (libraryId: string) => ["rag", "graph", libraryId] as const,
  ragTimelines: (libraryId = "") => ["rag", "timelines", libraryId] as const,
  ragTimeline: (docId: string) => ["rag", "timeline", docId] as const,
  ragOptimizer: (libraryId: string) => ["rag", "optimizer", libraryId] as const,
  ragUnifiedGraph: () => ["rag", "unified-graph"] as const,
  workflowDeploymentManifest: (name: string) => ["workflow", name, "deployment-manifest"] as const,

  // Safety and vault
  safetyRules: () => ["safety-rules"] as const,
  vault: () => ["vault"] as const,
  vaultSecret: (id: string) => ["vault", id] as const,
  vaultVersions: (id: string) => ["vault", id, "versions"] as const,
  vaultAudit: () => ["vault", "audit"] as const,

  // Processes (writes also invalidate QK.ontology(): a process is an ontology concept)
  processes: () => ["processes"] as const,
  processConfig: () => ["processes", "config"] as const,
  processIndustries: () => ["processes", "industries"] as const,
  processTree: (industryId: string) => ["processes", "tree", industryId] as const,
  processNode: (nodeId: string) => ["processes", "node", nodeId] as const,
  processDocuments: (nodeId: string) => ["processes", "node", nodeId, "documents"] as const,
  processDocument: (docId: string) => ["processes", "document", docId] as const,
  processTemplates: () => ["processes", "templates"] as const,
  processTemplate: (id: string) => ["processes", "templates", id] as const,
  processTemplateScopes: () => ["processes", "templates", "scopes"] as const,
  processUsage: (nodeId: string) => ["processes", "usage", nodeId] as const,
  processResolve: (goal: string) => ["processes", "resolve", goal] as const,

  // Rules
  rules: (filters: Record<string, unknown> = {}) => ["rules", filters] as const,
  ruleTypes: () => ["rules", "types"] as const,
  ruleCategories: () => ["rules", "categories"] as const,
  agentRules: (agentId: string) => ["rules", "agent", agentId] as const,
  agentRuleActivity: (agentId: string) => ["rules", "agent", agentId, "activity"] as const,
  workflowRules: (name: string) => ["rules", "workflow", name] as const,
  ruleEvents: (filters: Record<string, unknown> = {}) => ["rules", "events", filters] as const,

  // Observability
  observabilityStatus: () => ["observability", "status"] as const,
  traces: (filters: Record<string, unknown> = {}) => ["observability", "traces", filters] as const,
  trace: (id: string) => ["observability", "trace", id] as const,
  executionTrace: (id: string) => ["observability", "execution", id] as const,
  ruleVerdicts: (filters: Record<string, unknown> = {}) =>
    ["observability", "rules", filters] as const,
  tracedWorkflows: (hours = 24) => ["observability", "workflows", hours] as const,

  // Knowledge
  knowledgeItems: (filters: Record<string, unknown> = {}) =>
    ["knowledge", "items", filters] as const,
  knowledgeCounts: () => ["knowledge", "counts"] as const,
  knowledgeVocabulary: () => ["knowledge", "vocabulary"] as const,
  knowledgeSources: () => ["knowledge", "sources"] as const,
  knowledgeFeedback: (itemId: string) => ["knowledge", "feedback", itemId] as const,

  // Reviews
  reviews: (status = "pending") => ["reviews", status] as const,
  executionReviews: (executionId: string) => ["reviews", "execution", executionId] as const,
  review: (id: string) => ["reviews", "detail", id] as const,

  // Industry knowledge
  industry: () => ["industry"] as const,
  industryConfig: () => ["industry", "config"] as const,
  industryTree: () => ["industry", "tree"] as const,
  industryItems: (params: Record<string, unknown> = {}) => ["industry", "items", params] as const,
  industrySources: () => ["industry", "sources"] as const,
  industryUsage: (id: string) => ["industry", "usage", id] as const,
} as const;
