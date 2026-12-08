/**
 * Shared TypeScript models mirroring the backend's Pydantic models. Field names match the
 * JSON exactly. Under exactOptionalPropertyTypes, optional fields are `?: T | undefined`.
 */

// ── Agents ────────────────────────────────────────────────────────────

export interface GuardrailCategoryThresholds {
  sexual?: number | null | undefined;
  hate_and_discrimination?: number | null | undefined;
  violence_and_threats?: number | null | undefined;
  dangerous_and_criminal_content?: number | null | undefined;
  selfharm?: number | null | undefined;
  health?: number | null | undefined;
  financial?: number | null | undefined;
  law?: number | null | undefined;
  pii?: number | null | undefined;
  jailbreaking?: number | null | undefined;
  [category: string]: number | null | undefined;
}

export interface GuardrailModerationConfig {
  model_name?: string | null | undefined;
  custom_category_thresholds?: GuardrailCategoryThresholds | null | undefined;
  ignore_other_categories?: boolean | undefined;
  action?: "block" | "none" | undefined;
}

export interface GuardrailConfig {
  block_on_error?: boolean | undefined;
  moderation_llm_v1?: GuardrailModerationConfig | null | undefined;
  moderation_llm_v2?: GuardrailModerationConfig | null | undefined;
}

export interface Agent {
  id: string;
  name: string;
  model: string;
  instructions?: string | null | undefined;
  description?: string | null | undefined;
  tier?: string | null | undefined;
  tools?: Array<string | Record<string, unknown>> | undefined;
  document_library_ids?: string[] | undefined;
  connectors?: ConnectorRef[] | undefined;
  temperature?: number | null | undefined;
  top_p?: number | null | undefined;
  max_tokens?: number | null | undefined;
  random_seed?: number | null | undefined;
  frequency_penalty?: number | null | undefined;
  presence_penalty?: number | null | undefined;
  knowledge_graph?: boolean | undefined;
  guardrails?: GuardrailConfig[] | null | undefined;
  rules?: RuleRef[] | null | undefined;
  domains?: string[] | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  version?: number | undefined;
}

/** Pages are zero-based. */
export interface PaginatedAgents {
  items: Agent[];
  page: number;
  page_size: number;
  total_pages: number;
  count: number;
}

// ── Workflows ─────────────────────────────────────────────────────────

export type StepType = "agent" | "tool" | "connector" | "condition" | "transform" | "human_review";
export type WorkflowSourceKind = "planner" | "builder";

export interface NodeLayout {
  x: number;
  y: number;
}

export interface WorkflowStep {
  id: string;
  type: StepType;
  tier?: string | null | undefined;
  config: Record<string, unknown>;
  next_steps: string[];
  description?: string | null | undefined;
  parallel_group?: string | null | undefined;
}

export interface InputField {
  name: string;
  type: string;
  description?: string | undefined;
  required?: boolean | undefined;
  default?: unknown;
  enum?: string[] | undefined;
  accept?: string[] | undefined;
  multiple?: boolean | undefined;
  [key: string]: unknown;
}

export interface DocumentRef {
  document_id: string;
  library_id?: string | undefined;
  filename: string;
  mime_type?: string | undefined;
  size?: number | undefined;
  status?: string | undefined;
  url?: string | undefined;
}

export interface InputDocumentUpload extends DocumentRef {
  field: string;
  text_preview?: string | undefined;
}

export interface WorkflowDefinition {
  id?: string | null | undefined;
  name: string;
  description?: string | undefined;
  steps: WorkflowStep[];
  entry_step?: string | null | undefined;
  input_schema?: InputField[] | undefined;
  variables?: Record<string, unknown> | undefined;
  is_deployed?: boolean | undefined;
  archived?: boolean | undefined;
  source?: WorkflowSourceKind | undefined;
  ui_layout?: Record<string, NodeLayout> | undefined;
  published_hash?: string | null | undefined;
  rules?: RuleRef[] | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  version_no?: number | undefined;
}

export type IssueSeverity = "error" | "warning" | "info";

export interface ValidationIssue {
  severity: IssueSeverity;
  code?: string | undefined;
  message: string;
  step_id?: string | null | undefined;
  field?: string | null | undefined;
  fix?: string | null | undefined;
}

export interface ValidationResult {
  valid: boolean;
  issues: ValidationIssue[];
  errors?: ValidationIssue[] | undefined;
  warnings?: ValidationIssue[] | undefined;
}

// ── Revisions ─────────────────────────────────────────────────────────

export interface RevisionOperation {
  /** add_step | remove_step | update_step | rename_step | move_step | set_next_steps |
   *  set_parallel_group | set_entry_step | update_workflow | upsert_input | remove_input */
  op: string;
  step_id?: string | undefined;
  step?: WorkflowStep | undefined;
  [key: string]: unknown;
}

/** One changed field of a step: `field` is a step field, `next_steps` or `config.<key>`. */
export interface RevisionFieldChange {
  field: string;
  before: unknown;
  after: unknown;
}

/** Mirrors `workflow_revisions/diff.py` `diff_definitions`. */
export interface RevisionDiff {
  steps_added: string[];
  steps_removed: string[];
  steps_modified: Array<{ step_id: string; changes: RevisionFieldChange[] }>;
  edges_added: Array<[string, string]>;
  edges_removed: Array<[string, string]>;
  entry_step: { before: string | null; after: string | null };
  description: { before: string; after: string };
  inputs: { added: string[]; removed: string[]; modified: string[] };
  changed: boolean;
  stats: { added: number; removed: number; modified: number; edges: number; inputs: number };
}

/** Validation of the proposed definition, with what it introduces and resolves against the base. */
export interface RevisionValidation {
  valid: boolean;
  malformed?: boolean | undefined;
  issues: ValidationIssue[];
  error_count?: number | undefined;
  warning_count?: number | undefined;
  introduced: ValidationIssue[];
  resolved: ValidationIssue[];
}

export type RevisionStatus =
  "proposed" | "needs_clarification" | "applied" | "discarded" | "superseded" | "failed";

export interface RevisionTraceRow {
  layer: string;
  status: string;
  ms?: number | undefined;
  detail?: string | undefined;
  [key: string]: unknown;
}

/** One item of a refine turn's fix plan (`workflow_revisions/fix_plan.py`). */
export interface FixPlanItem {
  id: string;
  /** edit (a workflow operation) | code (an activity code fix) | check */
  kind: string;
  title: string;
  detail?: string | null | undefined;
  status: "pending" | "in_progress" | "completed" | "failed" | "skipped";
  note?: string | null | undefined;
  [key: string]: unknown;
}

/** Mirrors `workflow_revisions/store.py` `revision_to_dict`. */
export interface WorkflowRevision {
  id: string;
  workflow_name: string;
  status: RevisionStatus;
  origin?: string | null | undefined;
  instruction: string;
  base_hash?: string | null | undefined;
  summary: string;
  clarification?: string | null | undefined;
  reasoning?: string | null | undefined;
  error?: string | null | undefined;
  applied_version?: number | null | undefined;
  created_at?: string | null | undefined;
  resolved_at?: string | null | undefined;
  focus_step_ids: string[];
  operations: RevisionOperation[];
  notes: string[];
  diff: RevisionDiff | Record<string, never>;
  validation: RevisionValidation | Record<string, never>;
  proposed_definition?: WorkflowDefinition | null | undefined;
  trace: RevisionTraceRow[];
  plan?: { items?: FixPlanItem[]; [key: string]: unknown } | null | undefined;
}

export interface ProposeRevisionRequest {
  instruction?: string | undefined;
  focus_step_ids?: string[] | undefined;
  operations?: RevisionOperation[] | null | undefined;
  origin?: string | undefined;
}

export interface ApplyRevisionResult {
  revision: WorkflowRevision;
  version_no: number;
  workflow: WorkflowDefinition;
  valid?: boolean | undefined;
}

export interface WorkflowVersion {
  version_no: number;
  workflow_name?: string | undefined;
  semantic_hash?: string | undefined;
  /** builder | revision | restore | planner … */
  source?: string | undefined;
  label: string;
  revision_id?: string | null | undefined;
  step_count: number;
  created_at: string;
  definition?: WorkflowDefinition | null | undefined;
}

export interface WorkflowVersionList {
  workflow_name: string;
  versions: WorkflowVersion[];
  can_undo: boolean;
}

export interface RestoreVersionResult {
  version_no: number;
  workflow: WorkflowDefinition;
}

/** A one-click refine prompt (`workflow_revisions/suggestions.py`). */
export interface RevisionSuggestion {
  kind: "fix" | "improve" | string;
  title: string;
  prompt: string;
  severity?: string | undefined;
  code?: string | undefined;
  step_id?: string | null | undefined;
}

// ── Prerequisites ─────────────────────────────────────────────────────

export interface PrerequisiteAction {
  /** link | rebuild | vault | approve */
  type: string;
  label: string;
  to?: string | undefined;
  step_id?: string | undefined;
  tool_id?: string | undefined;
  name?: string | undefined;
  id?: string | null | undefined;
  [key: string]: unknown;
}

/** One row of `GET /api/workflows/{name}/prerequisites` (workflow_engine/prerequisites.py). */
export interface Prerequisite {
  id: string;
  category: string;
  title: string;
  /** met | unmet | warning */
  status: string;
  blocking: boolean;
  detail?: string | undefined;
  step_id?: string | null | undefined;
  instructions?: string[] | undefined;
  action?: PrerequisiteAction | null | undefined;
  [key: string]: unknown;
}

export interface PrerequisiteReport {
  workflow_name: string;
  ready: boolean;
  items: Prerequisite[];
  blocking_count?: number | undefined;
  warning_count?: number | undefined;
}

export interface RebuildActivityResult {
  status: string;
  message?: string | undefined;
  tool_name?: string | undefined;
  run_id?: string | undefined;
  workflow?: WorkflowDefinition | undefined;
}

export interface ScriptResult {
  workflow_name: string;
  code: string;
  line_count?: number | undefined;
  stale?: boolean | undefined;
}

// ── Builder catalog ───────────────────────────────────────────────────

export interface CatalogAgent {
  id: string;
  name: string;
  model?: string | null | undefined;
  description?: string | undefined;
  tier?: string | null | undefined;
  tools?: string[] | undefined;
  connectors?: string[] | undefined;
  domains?: string[] | undefined;
}

export interface CatalogTool {
  name: string;
  description?: string | undefined;
  parameters?: Record<string, unknown> | undefined;
  required?: string[] | undefined;
  status?: string | null | undefined;
  source?: "native" | "dynamic" | "builtin" | undefined;
}

export interface CatalogConnector {
  id: string;
  name: string;
  description?: string | undefined;
  icon_url?: string | null | undefined;
  is_directory?: boolean | undefined;
  is_authenticated?: boolean | undefined;
  active?: boolean | undefined;
  tools?: Array<{ name: string; description?: string; [key: string]: unknown }> | undefined;
}

export interface CatalogDomain {
  id: string;
  label: string;
  parent_id?: string | null | undefined;
  agent_count?: number | undefined;
}

export interface BuilderCatalog {
  agents: CatalogAgent[];
  tools: CatalogTool[];
  activities: CatalogTool[];
  connectors: CatalogConnector[];
  domains: CatalogDomain[];
  models?: Array<Record<string, unknown>> | undefined;
  tiers?: string[] | undefined;
}

// ── Tools ─────────────────────────────────────────────────────────────

export type ToolSource = "native" | "builtin" | "dynamic";

export interface Tool {
  /** Always a string here: Tool Service ids are numbers, native/built-in ids are "native-x"/"builtin-x". */
  id: string;
  name: string;
  description?: string | undefined;
  hash?: string | undefined;
  version?: string | undefined;
  version_no?: number | undefined;
  is_active?: boolean | undefined;
  schema?: Record<string, unknown> | undefined;
  parameters?: Record<string, unknown> | undefined;
  output_schema?: Record<string, unknown> | null | undefined;
  status?: string | undefined;
  source_code?: string | undefined;
  sandbox_output?: string | null | undefined;
  created_at?: string | null | undefined;
  mcp_published?: boolean | undefined;
  mcp_server_name?: string | null | undefined;
  purpose?: "tool" | "activity" | string | undefined;
  kind?: string | undefined;
  side_effects?: string | undefined;
  review_required?: boolean | undefined;
  spec?: ToolSpec | null | undefined;
  report?: ToolReport | null | undefined;
  secrets?: string[] | undefined;
  source?: ToolSource | undefined;
}

/** One manual run of a tool version (backend services/tool_testing.run_test). */
export type ToolTestOutcome =
  "call_failed" | "returned_error" | "wrong_output" | "passed" | "succeeded";

export interface ToolTestResult {
  tool_id: number | string;
  tool_name: string;
  version?: string | null | undefined;
  arguments: Record<string, unknown>;
  duration_ms: number;
  /** The worked example's output when one was picked, else null. */
  expected?: unknown;
  ok: boolean;
  outcome: ToolTestOutcome;
  error?: string | undefined;
  result?: unknown;
  /** Where the result differs from the expected output (wrong_output only). */
  mismatch?: string | null | undefined;
  missing_fields?: string[] | undefined;
}

export interface RebuildRequest {
  tool_id: string;
  error?: string | undefined;
  comment?: string | undefined;
  failing_input?: Record<string, unknown> | null | undefined;
  expected_output?: unknown;
  update_workflows?: boolean | undefined;
}

export interface ToolSpecExample {
  input: Record<string, unknown>;
  output?: unknown;
  note?: string | undefined;
}

export interface ToolSpec {
  name: string;
  description: string;
  purpose?: string | undefined;
  kind?: string | undefined;
  side_effects?: string | undefined;
  input_schema?: Record<string, unknown> | undefined;
  output_schema?: Record<string, unknown> | null | undefined;
  examples?: ToolSpecExample[] | undefined;
  secrets?: string[] | undefined;
  api_details?: string | undefined;
  expected_output_shape?: string | undefined;
  origin?: string | undefined;
  [key: string]: unknown;
}

/** One verification case (tool-service synthesis CaseReport.to_dict). */
export interface ToolCaseReport {
  case_id: string;
  origin?: string | undefined;
  ok: boolean;
  expectation?: string | undefined;
  detail?: string | undefined;
  input?: unknown;
  expected?: unknown;
  actual?: unknown;
}

/** One generation attempt (tool-service Attempt.to_dict). */
export interface ToolAttempt {
  n: number;
  stage: string;
  ok: boolean;
  diagnostic?: string | undefined;
  fault?: string | undefined;
  model?: string | undefined;
}

/**
 * How a version was verified. A synthesised version has the full report; a hand edit or import
 * has `history` as a short text ("hand edit of v3", "imported").
 */
export interface ToolReport {
  history?: ToolAttempt[] | string | undefined;
  model?: string | undefined;
  attempts?: number | undefined;
  cases?: ToolCaseReport[] | undefined;
  weak_plan?: boolean | undefined;
  arbitration?: Record<string, unknown>[] | undefined;
  corrected_examples?: { case_id: string; was: unknown; now: unknown }[] | undefined;
  request_hash?: string | undefined;
  warnings?: string[] | undefined;
  elapsed_seconds?: number | undefined;
  [key: string]: unknown;
}

// ── Executions ────────────────────────────────────────────────────────

export type ExecutionStatus =
  | "PENDING"
  | "RUNNING"
  | "RETRYING_AFTER_ERROR"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED"
  | "TERMINATED"
  | "TIMED_OUT"
  | "CONTINUED_AS_NEW";

export interface ExecutionStep {
  step_id: string;
  type?: string | undefined;
  name?: string | undefined;
  status: string;
  started_at?: string | null | undefined;
  finished_at?: string | null | undefined;
  duration_ms?: number | null | undefined;
  input?: unknown;
  output?: unknown;
  error?: string | null | undefined;
  attempt?: number | undefined;
  activity_type?: string | undefined;
  [key: string]: unknown;
}

export interface ExecutionDetail {
  execution_id: string;
  run_id?: string | undefined;
  workflow_name: string;
  workflow_type?: string | undefined;
  status: ExecutionStatus | string;
  start_time?: string | null | undefined;
  close_time?: string | null | undefined;
  duration_ms?: number | null | undefined;
  input?: unknown;
  result?: unknown;
  error?: string | null | undefined;
  steps?: ExecutionStep[] | undefined;
  pending_reviews?: number | undefined;
  task_queue?: string | undefined;
  [key: string]: unknown;
}

export interface ExecutionSummary {
  execution_id: string;
  run_id?: string | undefined;
  workflow_name: string;
  status: ExecutionStatus | string;
  start_time?: string | null | undefined;
  close_time?: string | null | undefined;
  duration_ms?: number | null | undefined;
  user_id?: string | null | undefined;
}

export interface ExecutionListResponse {
  executions: ExecutionSummary[];
  next_page_token?: string | null | undefined;
  count?: number | undefined;
}

export interface TraceSpan {
  span_id: string;
  parent_id?: string | null | undefined;
  name: string;
  kind?: string | undefined;
  start_ms: number;
  end_ms?: number | null | undefined;
  status?: string | undefined;
  attributes?: Record<string, unknown> | undefined;
}

export interface TraceSummary {
  execution_id: string;
  status?: string | undefined;
  duration_ms?: number | null | undefined;
  event_count?: number | undefined;
  activities?: number | undefined;
  failures?: number | undefined;
  retries?: number | undefined;
  spans?: TraceSpan[] | undefined;
  [key: string]: unknown;
}

export interface LogLine {
  timestamp: string;
  level: string;
  message: string;
  source?: string | undefined;
  step_id?: string | null | undefined;
  [key: string]: unknown;
}

export interface ExecutionLogsResponse {
  execution_id: string;
  lines: LogLine[];
  source?: string | undefined;
  truncated?: boolean | undefined;
}

export interface WorkflowMetrics {
  workflow_name: string;
  total: number;
  completed: number;
  failed: number;
  running?: number | undefined;
  success_rate?: number | undefined;
  avg_duration_ms?: number | null | undefined;
  p95_duration_ms?: number | null | undefined;
  [key: string]: unknown;
}

// ── Connectors ────────────────────────────────────────────────────────

export type ConnectorVisibility = "shared_org" | "shared_workspace" | "private";
/** Broadest first: the order credentials and activation are resolved in. */
export type ConnectorScope = "organization" | "workspace" | "user";

export interface Connector {
  id: string;
  name: string;
  description?: string | undefined;
  server?: string | undefined;
  icon_url?: string | null | undefined;
  system_prompt?: string | null | undefined;
  visibility?: ConnectorVisibility | undefined;
  is_directory?: boolean | undefined;
  is_authenticated?: boolean | undefined;
  auth_type?: string | undefined;
  active?: boolean | undefined;
  created_at?: string | null | undefined;
  connection_config?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

export interface ConnectorTool {
  name: string;
  description?: string | undefined;
  input_schema?: Record<string, unknown> | undefined;
  active?: boolean | undefined;
  requires_confirmation?: boolean | undefined;
}

export interface ConnectorRef {
  connector_id: string;
  include?: string[] | null | undefined;
  exclude?: string[] | null | undefined;
  requires_confirmation?: string[] | null | undefined;
}

// ── Libraries and ontology ────────────────────────────────────────────

export interface Library {
  id: string;
  name: string;
  description?: string | undefined;
  nb_documents?: number | undefined;
  total_size?: number | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
}

export interface LibraryDocument {
  id: string;
  name: string;
  library_id?: string | undefined;
  mime_type?: string | undefined;
  size?: number | undefined;
  status?: string | undefined;
  created_at?: string | null | undefined;
  source_url?: string | null | undefined;
}

export type SchemeId = string;
export type Predicate =
  | "has_tier"
  | "has_agent_type"
  | "has_pattern"
  | "serves_domain"
  | "handles_data_class"
  | "requires_capability"
  | "provides_capability"
  | "egresses_to"
  | "implements_process"
  | string;
export type SubjectType =
  "agent" | "tool" | "workflow" | "connector" | "library" | "document" | string;

export interface ConceptScheme {
  id: SchemeId;
  label: string;
  description?: string | undefined;
  /** Closed schemes (agent_type, agent_pattern) refuse edits on the server. */
  closed?: boolean | undefined;
  concept_count?: number | undefined;
}

export interface Concept {
  id: string;
  scheme_id: SchemeId;
  label: string;
  parent_id?: string | null | undefined;
  definition?: string | undefined;
  synonyms?: string[] | undefined;
  /** Depth from the scheme root (0 = top), with its level name (industry, domain, subdomain …). */
  level?: number | undefined;
  level_name?: string | undefined;
  children?: number | undefined;
  usage_count?: number | undefined;
}

export type AnnotationMap = Record<string, string[]>;

export interface AnnotationRow {
  id?: number | undefined;
  subject_type: SubjectType;
  subject_id: string;
  predicate: Predicate;
  concept_id: string;
  source?: string | undefined;
  subject_name?: string | undefined;
  concept_label?: string | undefined;
}

export interface ConceptUsage {
  concept_id: string;
  children: number;
  annotations: number;
  subjects: Array<{ subject_type: SubjectType; subject_id: string; predicate: Predicate }>;
  processes: unknown[];
  documents: number;
}

export interface ClassificationResult {
  annotations: AnnotationMap;
  tier?: string | null | undefined;
  reasoning?: string | undefined;
  confidence?: number | undefined;
}

export interface KnowledgeEntry {
  id: string;
  title: string;
  body: string;
  concept_id?: string | null | undefined;
  tags?: string[] | undefined;
}

export interface TierOption {
  value: string;
  label: string;
  description?: string | undefined;
  model?: string | undefined;
}

export interface OntologyOverview {
  seeded: boolean;
  counts: Record<string, number>;
  schemes: ConceptScheme[];
  predicates: string[];
  subject_types: string[];
  level_names: { domain: string[]; process: string[] };
  [key: string]: unknown;
}

/** A node of `/api/ontology/graph` (app/ontology/graph.py `_node`). */
export interface OntologyGraphNode {
  id: string;
  label: string;
  kind: string;
  scheme?: string | undefined;
  level?: number | undefined;
  definition?: string | undefined;
  subject_id?: string | undefined;
  description?: string | null | undefined;
  purpose?: string | null | undefined;
  concept_id?: string | undefined;
  is_active?: boolean | undefined;
  knowledge_kind?: string | undefined;
  rollup?: Record<string, number> | undefined;
  rollup_total?: number | undefined;
  degree?: number | undefined;
  [key: string]: unknown;
}

export interface OntologyGraphEdge {
  id?: string | undefined;
  source: string;
  target: string;
  kind: string;
  label?: string | undefined;
}

export interface OntologyGraph {
  nodes: OntologyGraphNode[];
  edges: OntologyGraphEdge[];
  counts?: Record<string, number> | undefined;
  totals?: { nodes: number; edges: number; concepts: number; annotations: number } | undefined;
  kinds?: string[] | undefined;
  predicates?: Record<string, string> | undefined;
  composition_kinds?: string[] | undefined;
  truncated?: boolean | undefined;
}

// ── RAG ───────────────────────────────────────────────────────────────

export type DocumentStatus =
  "pending" | "processing" | "extracted" | "indexed" | "failed" | "draft" | string;

/** A tracked document (app/rag/store.py `_document_dict`), plus the listing's `size` / `in_library`. */
export interface RagDocument {
  id: number;
  library_id: string;
  provider_doc_id: string;
  filename: string;
  status: DocumentStatus;
  mime_type?: string | null | undefined;
  error?: string | null | undefined;
  char_count?: number | undefined;
  chunk_count?: number | undefined;
  rules?: string | null | undefined;
  trace_id?: string | null | undefined;
  ontology_version?: number | null | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  size?: number | null | undefined;
  in_library?: boolean | undefined;
}

export interface DraftEntity {
  id?: string | undefined;
  name: string;
  type: string;
  description?: string | undefined;
  aliases?: string[] | undefined;
  properties?: Record<string, unknown> | undefined;
}

export interface DraftRelation {
  source: string;
  target: string;
  predicate: string;
  description?: string | undefined;
  confidence?: number | undefined;
}

export interface ExtractionDraft {
  id?: number | undefined;
  document_id: number;
  entities: DraftEntity[];
  relations: DraftRelation[];
  entity_count?: number | undefined;
  relation_count?: number | undefined;
  status?: string | undefined;
  model?: string | null | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
}

/** One library on `/api/rag/overview`. */
export interface LibraryCard {
  id: string;
  name: string;
  description?: string | null | undefined;
  document_count?: number | null | undefined;
  tracked: number;
  graphed: number;
  pending: number;
  failed: number;
  entities: number;
  relations: number;
  has_rules: boolean;
  serves_domain: string[];
  ontology_version?: number | null | undefined;
  content_types: string[];
}

/** Neo4j status (app/rag/graph_store.status). */
export interface GraphStatus {
  available: boolean;
  uri?: string | null | undefined;
  database?: string | null | undefined;
  reason?: string | null | undefined;
  entities?: number | undefined;
  relations?: number | undefined;
  [key: string]: unknown;
}

/** An entity of the knowledge graph snapshot (app/rag/graph_store.py). */
export interface RagGraphNode {
  id: string;
  name?: string | null | undefined;
  type?: string | null | undefined;
  library_id?: string | null | undefined;
  description?: string | null | undefined;
  aliases?: string[] | undefined;
  confidence?: number | null | undefined;
  [key: string]: unknown;
}

export interface RagGraphEdge {
  source: string;
  target: string;
  predicate: string;
  evidence?: string | null | undefined;
  confidence?: number | null | undefined;
  doc_id?: number | null | undefined;
}

export interface GraphSnapshot {
  nodes: RagGraphNode[];
  edges: RagGraphEdge[];
  truncated?: boolean | undefined;
  available?: boolean | undefined;
  scope?: string | undefined;
}

/** One stage row (app/rag/timeline.py `_event_dict`); written on open and again on close. */
export interface TimelineEvent {
  id: number | string;
  trace_id: string;
  parent_id?: number | string | null | undefined;
  scope?: string | null | undefined;
  subject?: string | null | undefined;
  stage: string;
  status: string;
  message?: string | undefined;
  meta?: Record<string, unknown> | null | undefined;
  seq?: number | undefined;
  started_at?: string | null | undefined;
  ended_at?: string | null | undefined;
  duration_ms?: number | null | undefined;
}

export interface TimelineTrace {
  trace_id: string;
  subject?: string | undefined;
  scope?: string | undefined;
  status?: string | undefined;
  started_at?: string | undefined;
  events: TimelineEvent[];
  [key: string]: unknown;
}

export interface QueryPlan {
  query: string;
  rewritten?: string | undefined;
  entities?: string[] | undefined;
  domains?: string[] | undefined;
  hops?: number | undefined;
  strategy?: string | undefined;
}

export interface MatchedEntity {
  id: string;
  name: string;
  type: string;
  score?: number | undefined;
  library_id?: string | undefined;
}

export interface RetrievedRelation {
  source: string;
  target: string;
  predicate: string;
  description?: string | undefined;
  document_id?: string | undefined;
}

/** `/api/rag/search`: the graph retrieval plus the text the knowledge tool would hand an agent. */
export interface SearchResult {
  query: string;
  found: boolean;
  libraries: string[];
  domains: string[];
  graph: {
    available?: boolean | undefined;
    reason?: string | undefined;
    plan?: QueryPlan | Record<string, unknown> | undefined;
    entities: MatchedEntity[];
    relations: RetrievedRelation[];
    passages: Array<Record<string, unknown>>;
  };
  rendered?: string | undefined;
}

// ── Chat and uploads ──────────────────────────────────────────────────

export type AttachmentKind = "image" | "document" | "audio" | "file";

export interface Attachment {
  upload_id: string;
  kind: AttachmentKind;
  filename: string;
  mime: string;
  size?: number | undefined;
  url?: string | undefined;
  /** A local object URL for the composer preview; never sent. */
  preview?: string | undefined;
}

export type SupportMode = "native" | "converted" | "text" | "unsupported" | string;

export interface InputSupport {
  model?: string | null | undefined;
  api: string;
  kinds: Record<string, { mode: SupportMode; extensions: string[] }>;
}

export interface UploadResult {
  upload_id: string;
  filename: string;
  kind: AttachmentKind;
  mime: string;
  size: number;
  url: string;
  image_url?: string | undefined;
  image_mime?: string | undefined;
}

export interface Message {
  id: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  timestamp: string;
  thinking?: string | undefined;
  attachments?: Attachment[] | undefined;
  agentConfig?: AgentConfigEvent | undefined;
  tools?:
    Array<{ name: string; arguments?: unknown; result?: unknown; error?: string }> | undefined;
  error?: string | undefined;
  pending?: boolean | undefined;
  model?: string | undefined;
  runId?: string | undefined;
  /** What the agent's rules decided on this turn. */
  rules?: RuleOutcome[] | undefined;
}

export interface ChatSession {
  id: string;
  type: "chat" | "agent" | "orchestrator";
  agentId: string | null;
  title: string;
  messages: Message[];
  conversationId: string | null;
  createdAt: string;
  updatedAt: string;
}

// ── Health and events ─────────────────────────────────────────────────

export interface HealthResponse {
  status: string;
  services?:
    | Record<
        string,
        { status: string; detail?: string; latency_ms?: number; [key: string]: unknown }
      >
    | undefined;
  version?: string | undefined;
  [key: string]: unknown;
}

export interface AgentConfigEvent {
  agent_id?: string | undefined;
  name?: string | undefined;
  model?: string | undefined;
  tier?: string | undefined;
  tools?: string[] | undefined;
  connectors?: string[] | undefined;
  instructions?: string | undefined;
  reused?: boolean | undefined;
}

export interface OrchestrateDoneEvent {
  conversation_id?: string | undefined;
  agent_id?: string | undefined;
  response?: string | undefined;
  usage?: Record<string, number> | undefined;
  duration_ms?: number | undefined;
}

// ── Rules ─────────────────────────────────────────────────────────────

export type RuleScope = "agent" | "workflow" | "both";
/** app/rules/catalog.py ENFORCEMENTS. */
export type RuleEnforcement = "block" | "warn" | "fix" | string;
/** app/rules/catalog.py OUTCOMES. */
export type RuleOutcomeKind = "passed" | "applied" | "fixed" | "warned" | "blocked" | string;
/** Who put a rule on a subject: always-on, targeted by a person, picked by hand, or suggested by the AI. */
export type RuleAppliedBy = "always" | "targeted" | "user" | "ai";
export type RuleApplies = "always" | "targeted" | "ai";

/** app/rules/catalog.py ParamField.to_dict. */
export interface RuleParamField {
  key: string;
  label: string;
  /** tags | multiselect | number | select | checkboxes | toggle | text */
  kind: string;
  default?: unknown;
  help?: string | undefined;
  options?: Array<{ value: string; label: string }> | null | undefined;
  /** tools | connectors | models: choices come from the live inventory. */
  options_source?: string | null | undefined;
  min?: number | null | undefined;
  max?: number | null | undefined;
}

/** app/rules/catalog.py RuleType.to_dict. */
export interface RuleType {
  key: string;
  scope: "agent" | "workflow";
  name: string;
  description: string;
  category: string;
  icon: string;
  checkpoints: string[];
  checkpoint_labels: string[];
  enforcements: RuleEnforcement[];
  default_enforcement: RuleEnforcement;
  summary: string;
  params: RuleParamField[];
  enforcement_help: Record<string, string>;
  defaults: Record<string, unknown>;
}

/** app/rules/store.py _rule_dict (plus `usage` on the list). */
export interface Rule {
  id: string;
  scope: "agent" | "workflow";
  type: string;
  name: string;
  description: string;
  params: Record<string, unknown>;
  enforcement: RuleEnforcement;
  always_on: boolean;
  targets: string[];
  applies: RuleApplies;
  enabled: boolean;
  source: string;
  summary: string;
  category: string | null;
  type_category?: string | null | undefined;
  icon: string;
  checkpoints: string[];
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  usage?: { agents: number } | undefined;
}

/** app/rules/store.py _category_dict, and the built-in categories of list_categories. */
export interface RuleCategory {
  id: string;
  name: string;
  description: string;
  color: string;
  icon: string;
  builtin: boolean;
  scope?: RuleScope | undefined;
  scopes?: string[] | undefined;
  rule_types: string[];
  default_enforcement?: string | null | undefined;
  default_applies?: string | null | undefined;
  rules: number;
  created_at?: string | null | undefined;
}

/** A rule picked for one agent or workflow. */
export interface RuleRef {
  rule_id: string;
  source?: "user" | "ai" | undefined;
  reason?: string | null | undefined;
}

/** One entry of `/api/rules/suggest` (`selected`). */
export interface RuleSuggestion {
  rule_id: string;
  name: string;
  reason: string;
  source: "ai";
}

export interface RuleSuggestionResult {
  selected: RuleSuggestion[];
  reasoning: string;
  decided: boolean;
}

/** A rule as applied to an agent or workflow (`/api/rules/agents/{id}`, `/api/rules/workflows/{name}`). */
export interface AgentRuleEntry extends Rule {
  applied_by: RuleAppliedBy;
  reason: string;
}

/** app/rules/store.py _event_dict. */
export interface RuleEvent {
  id: number | string;
  rule_id: string;
  rule_name?: string | null | undefined;
  scope: string;
  subject_id: string;
  checkpoint?: string | null | undefined;
  outcome: RuleOutcomeKind;
  message?: string | null | undefined;
  detail?: Record<string, unknown> | string | null | undefined;
  conversation_id?: string | null | undefined;
  execution_id?: string | null | undefined;
  step_id?: string | null | undefined;
  created_at: string;
}

/** app/rules/runtime.summarise: the best outcome per rule. */
export interface RuleOutcome {
  rule_id: string | null;
  name?: string | null | undefined;
  outcome: RuleOutcomeKind;
  message?: string | undefined;
  checkpoint?: string | null | undefined;
}

export interface AgentRuleActivity {
  activity: {
    rules: Array<{
      rule_id: string;
      rule_name?: string | null;
      counts: Record<string, number>;
      last: RuleEvent;
    }>;
    recent: RuleEvent[];
  };
  recent_blocks: RuleEvent[];
}

export interface WorkflowRulesView {
  rules: AgentRuleEntry[];
  events: RuleEvent[];
}

/** The planner's `rules_selected` / `workflow_rules_selected` event. */
export interface RulesSelectedEvent {
  scope?: string | undefined;
  selected: RuleSuggestion[];
  always_on?: Array<{ id?: string; rule_id?: string; name: string }> | undefined;
  reasoning?: string | undefined;
  decided?: boolean | undefined;
}
