/** Rules: types, CRUD and restore, categories, per-agent and per-workflow rules, events and suggestions. */
import { del, get, patch, post, put } from "./client";
import type {
  AgentRuleActivity,
  AgentRuleEntry,
  Rule,
  RuleCategory,
  RuleEvent,
  RuleRef,
  RuleSuggestionResult,
  RuleType,
  WorkflowRulesView,
} from "@/types";

const e = encodeURIComponent;

function listOf<T>(r: unknown, key: string): T[] {
  if (Array.isArray(r)) return r as T[];
  const v = (r as Record<string, unknown> | null)?.[key];
  return Array.isArray(v) ? (v as T[]) : [];
}

export interface RuleInput {
  type: string;
  name?: string | undefined;
  description?: string | undefined;
  params?: Record<string, unknown> | undefined;
  enforcement?: string | null | undefined;
  always_on?: boolean | undefined;
  enabled?: boolean | undefined;
  category?: string | null | undefined;
  targets?: string[] | null | undefined;
}

export interface CategoryInput {
  name: string;
  description?: string | undefined;
  color?: string | undefined;
  icon?: string | undefined;
  scope?: "agent" | "workflow" | "both" | undefined;
  rule_types?: string[] | undefined;
  default_enforcement?: string | null | undefined;
  default_applies?: string | null | undefined;
}

export const rulesApi = {
  types: (scope = "") =>
    get<unknown>("/api/rules/types", { params: scope ? { scope } : {} }).then((r) =>
      listOf<RuleType>(r, "types"),
    ),
  checkpoints: () =>
    get<{ checkpoints: Record<string, string> }>("/api/rules/types").then(
      (r) => r.checkpoints ?? {},
    ),
  list: (scope = "") =>
    get<unknown>("/api/rules", { params: scope ? { scope } : {} }).then((r) =>
      listOf<Rule>(r, "rules"),
    ),
  create: (body: RuleInput) => post<Rule>("/api/rules", body),
  update: (id: string, body: Partial<RuleInput>) => patch<Rule>(`/api/rules/${e(id)}`, body),
  remove: (id: string) => del<{ deleted: boolean }>(`/api/rules/${e(id)}`),
  restore: (id: string) => post<Rule>(`/api/rules/${e(id)}/restore`),

  categories: () =>
    get<unknown>("/api/rules/categories").then((r) => listOf<RuleCategory>(r, "categories")),
  createCategory: (body: CategoryInput) => post<RuleCategory>("/api/rules/categories", body),
  updateCategory: (id: string, body: Partial<CategoryInput>) =>
    patch<RuleCategory>(`/api/rules/categories/${e(id)}`, body),
  removeCategory: (id: string) => del<{ deleted: boolean }>(`/api/rules/categories/${e(id)}`),

  agentRules: (agentId: string) =>
    get<unknown>(`/api/rules/agents/${e(agentId)}`).then((r) => listOf<AgentRuleEntry>(r, "rules")),
  setAgentRules: (agentId: string, rules: RuleRef[]) =>
    put<{ rules: AgentRuleEntry[]; outcomes: import("@/types").RuleOutcome[] }>(
      `/api/rules/agents/${e(agentId)}`,
      { rules },
    ),
  agentActivity: (agentId: string) =>
    get<AgentRuleActivity>(`/api/rules/agents/${e(agentId)}/activity`),
  workflowRules: (name: string) => get<WorkflowRulesView>(`/api/rules/workflows/${e(name)}`),
  events: (
    params: {
      scope?: string;
      subject_id?: string;
      rule_id?: string;
      outcome?: string;
      include_passed?: boolean;
      limit?: number;
    } = {},
  ) => get<unknown>("/api/rules/events", { params }).then((r) => listOf<RuleEvent>(r, "events")),
  suggest: (body: {
    scope?: string;
    name?: string | null;
    description?: string | null;
    instructions?: string | null;
    tier?: string | null;
    model?: string | null;
    tools?: unknown[];
    connectors?: unknown[];
    definition?: Record<string, unknown> | null;
  }) => post<RuleSuggestionResult>("/api/rules/suggest", body),
};
