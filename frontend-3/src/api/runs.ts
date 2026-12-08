/** Background runs: creation pipelines that keep going when the page that started them is closed. */
import { get, post } from "./client";
import type { ProcessKnowledgeRequest } from "./processes";

const e = encodeURIComponent;

export type RunKind =
  | "workflow_plan"
  | "agent"
  | "tool_synthesis"
  | "activity_synthesis"
  | "workflow_refine"
  | "workflow_verify"
  | "agent_evaluate";

export type RunStatus = "running" | "completed" | "failed" | "cancelled" | "interrupted";

export interface RunProgress {
  total?: number | undefined;
  done?: number | undefined;
  /** 0–1 */
  fraction?: number | undefined;
  label?: string | undefined;
  note?: string | undefined;
}

export interface BackgroundRun {
  id: string;
  kind: RunKind | string;
  title: string;
  status: RunStatus;
  request?: Record<string, unknown> | null | undefined;
  result?: unknown;
  error?: string | null | undefined;
  progress?: RunProgress | null | undefined;
  last_seq?: number | undefined;
  created_at: string;
  updated_at?: string | null | undefined;
  finished_at?: string | null | undefined;
}

export interface RunReport {
  run: BackgroundRun;
  events?: Array<Record<string, unknown>> | undefined;
  summary?: string | undefined;
  [key: string]: unknown;
}

export type PrerequisiteCategory =
  "credential" | "url" | "setting" | "integration" | "database" | string;
export type PrerequisiteStatus =
  | "missing"
  | "found"
  | "answered"
  | "skipped"
  | "deferred"
  | "connector"
  | "code"
  | "database"
  | "not_needed"
  | string;

export interface PrerequisiteConnectorOption {
  id: string;
  name: string;
  title?: string | undefined;
  description?: string | undefined;
  is_authenticated: boolean;
  is_directory: boolean;
  match: number | string;
}

export interface PrerequisiteConnectionOption {
  id: string;
  name: string;
  label?: string | undefined;
  engine: string;
  database?: string | undefined;
  access: "read_only" | "read_write";
  status: string;
  match: number | string;
}

export interface PrerequisiteItem {
  key: string;
  name?: string | undefined;
  label?: string | undefined;
  category: PrerequisiteCategory;
  status: PrerequisiteStatus;
  description?: string | undefined;
  why?: string | undefined;
  in_vault?: boolean | undefined;
  secret_id?: string | null | undefined;
  value?: string | null | undefined;
  auto?: boolean | undefined;
  alternative?: string | undefined;
  instruction?: string | undefined;
  used_by?: string[] | undefined;
  candidates?:
    Array<{ id: string; name: string; label?: string; hint?: string; match?: number }> | undefined;
  /** The key of the integration a credential serves. */
  integration?: string | undefined;
  connectors?: PrerequisiteConnectorOption[] | undefined;
  operations?: string[] | undefined;
  connector_id?: string | undefined;
  connector_name?: string | undefined;
  engine?: string | undefined;
  tables?: string[] | undefined;
  access?: "read_only" | "read_write" | undefined;
  connections?: PrerequisiteConnectionOption[] | undefined;
  connection_id?: string | undefined;
  connection_name?: string | undefined;
}

export type PrerequisiteAnswer =
  | { key: string; action: "vault"; secret_id: string }
  | { key: string; action: "text"; text: string }
  | { key: string; action: "skip"; instruction?: string | undefined }
  | { key: string; action: "defer" }
  | { key: string; action: "connector"; connector_id: string }
  | { key: string; action: "code" }
  | { key: string; action: "database"; connection_id: string };

export interface Placement {
  definition?: Record<string, unknown> | undefined;
  after_step_id?: string | null | undefined;
  before_step_ids?: string[] | undefined;
}

export const runsApi = {
  list: (params: { status?: string; kind?: string; limit?: number } = {}) =>
    get<{ runs: BackgroundRun[] } | BackgroundRun[]>("/api/runs", { params }).then((r) =>
      Array.isArray(r) ? r : (r.runs ?? []),
    ),
  get: (id: string) => get<BackgroundRun>(`/api/runs/${e(id)}`),
  report: (id: string) => get<RunReport>(`/api/runs/${e(id)}/report`),
  cancel: (id: string) => post<BackgroundRun>(`/api/runs/${e(id)}/cancel`),

  startWorkflowPlan: (goal: string, process_knowledge?: ProcessKnowledgeRequest | null) =>
    post<BackgroundRun>(
      "/api/runs/workflow-plan",
      process_knowledge ? { goal, process_knowledge } : { goal },
    ),
  startAgent: (body: {
    query: string;
    agent_id?: string | null;
    conversation_id?: string | null;
    tier?: string | null;
    image_base64?: string | null;
    image_mime?: string | null;
    process_knowledge?: ProcessKnowledgeRequest | null;
  }) => post<BackgroundRun>("/api/runs/agent", body),
  startSynthesis: (
    task: string,
    purpose: "tool" | "activity" = "tool",
    placement?: Placement | null,
  ) =>
    post<BackgroundRun>(
      "/api/runs/synthesis",
      placement ? { task, purpose, placement } : { task, purpose },
    ),
  startRebuild: (body: {
    tool_id: string;
    error?: string;
    comment?: string;
    failing_input?: Record<string, unknown> | null;
    expected_output?: unknown;
    update_workflows?: boolean;
  }) => post<BackgroundRun>("/api/runs/rebuild", body),
  startWorkflowRefine: (body: {
    workflow_name: string;
    instruction?: string;
    focus_step_ids?: string[];
    origin?: "editor" | "planner";
    execution_id?: string | null;
  }) => post<BackgroundRun>("/api/runs/workflow-refine", body),
  startWorkflowVerify: (workflow_name: string) =>
    post<BackgroundRun>("/api/runs/workflow-verify", { workflow_name }),
  startAgentEvaluate: (agent_id: string) =>
    post<BackgroundRun>("/api/runs/agent-evaluate", { agent_id }),

  /** Moves a decision's countdown deadline. */
  extendDecision: (id: string, decisionId: string, seconds = 300) =>
    post<{ deadline: string }>(`/api/runs/${e(id)}/decisions/${e(decisionId)}/extend`, { seconds }),
  decide: (
    id: string,
    decisionId: string,
    choice: string,
    extra: { message?: string; answers?: PrerequisiteAnswer[] } = {},
  ) =>
    post<{ accepted: boolean; choice: string }>(`/api/runs/${e(id)}/decisions/${e(decisionId)}`, {
      choice,
      ...extra,
    }),
};

/** `after` lets a client resume a stream from its last seen sequence number. */
export function eventsUrl(id: string, after = 0): string {
  return `/api/runs/${e(id)}/events?after=${after}`;
}
