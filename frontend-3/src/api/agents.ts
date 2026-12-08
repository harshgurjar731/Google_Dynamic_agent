/** The agents API: list (paged and sorted), get, create, update and delete. */
import { del, get, patch, post } from "./client";
import type { Agent, ConnectorRef, GuardrailConfig, PaginatedAgents, RuleRef } from "@/types";

const e = encodeURIComponent;

export interface AgentInput {
  name: string;
  model?: string | undefined;
  instructions?: string | undefined;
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
}

export const agentsApi = {
  /** `page` is zero-based; `sort` is newest | oldest | name | name_desc. */
  list: (params: { page?: number; page_size?: number; sort?: string } = {}) =>
    get<PaginatedAgents>("/api/agents", { params }),
  /** The full list including guardrails (the list endpoint returns every field). */
  withGuardrailList: (
    params: { page?: number; page_size?: number } = { page: 0, page_size: 100 },
  ) => get<PaginatedAgents>("/api/agents", { params }).then((r) => r.items ?? []),
  get: (id: string) => get<Agent>(`/api/agents/${e(id)}`),
  create: (body: AgentInput) => post<Agent>("/api/agents", body),
  update: (id: string, body: Partial<AgentInput>) => patch<Agent>(`/api/agents/${e(id)}`, body),
  remove: (id: string) => del<{ deleted?: boolean; id?: string }>(`/api/agents/${e(id)}`),
};
