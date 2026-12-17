/**
 * Settings API: every configurable value of the backend and the Tool Service (`app_settings`,
 * Tool Service `runtime_settings`), the Vertex AI model catalog, the public UI config and cleanup.
 */
import { get, post, put } from "./client";

export type SettingType =
  "string" | "int" | "float" | "bool" | "enum" | "model" | "model_list" | "secret" | "json";
export type SettingTarget = "backend" | "tool_service";
export type SettingSource = "override" | "env" | "default";

export interface ModelStatus {
  status: "ok" | "unchecked" | "unknown" | "deprecated" | "retired" | "incapable";
  model: string;
  message?: string | undefined;
  replacement?: string | null | undefined;
  date?: string | undefined;
  capability?: string | undefined;
  /** The replacement is the review's pick (fits the setting), not Google's named successor. */
  suggested?: boolean | undefined;
}

/** What a setting uses a model for; the catalog groups models the same way. */
export type ModelKind = "chat" | "image" | "embedding" | "other";

/** `SettingsStore.describe` (backend core.py; the Tool Service mirrors it). */
export interface SettingItem {
  key: string;
  section: string;
  label: string;
  description: string;
  type: SettingType;
  value: unknown;
  default: unknown;
  source: SettingSource;
  overridden: boolean;
  /** Files that read the setting. */
  used_in: string[];
  impact: string;
  apply: "live" | "restart";
  restart_pending: boolean;
  editable: boolean;
  options: string[] | null;
  option_labels: Record<string, string> | null;
  minimum: number | null;
  maximum: number | null;
  unit: string | null;
  capability: string | null;
  group: string | null;
  allow_none: boolean;
  exclude_models: string[] | null;
  exclude_reason: string | null;
  low_effect: string | null;
  high_effect: string | null;
  target: SettingTarget;
  /** Model settings only: the catalog status of each model named. */
  model_status?: ModelStatus[] | undefined;
}

export interface SettingSection {
  id: string;
  title: string;
  description: string;
  icon: string;
  category: string;
  settings: SettingItem[];
}

export interface CatalogMeta {
  fetched_at: string | null;
  source: string | null;
  model_count: number;
  error: string | null;
  error_at?: string | null | undefined;
  refresh_hours?: number | undefined;
}

export interface SettingsResponse {
  sections: SettingSection[];
  tool_service: { reachable: boolean; error: string | null; url: string };
  catalog: CatalogMeta;
  restart_pending: boolean;
}

export interface CatalogModel {
  id: string;
  name: string;
  description: string;
  /** One line on the jobs the model suits. */
  best_for?: string | undefined;
  kind?: ModelKind | string | undefined;
  /** large | medium | small when the model backs a tier. */
  tier?: string | null | undefined;
  /** Catalog position, best first inside each kind. */
  order?: number | undefined;
  type: string;
  owned_by: string;
  created?: unknown;
  max_context_length?: number | null | undefined;
  aliases: string[];
  deprecation?: string | null | undefined;
  deprecation_replacement_model?: string | null | undefined;
  default_model_temperature?: number | null | undefined;
  capabilities: Record<string, boolean>;
}

export interface ModelCatalog extends CatalogMeta {
  models: CatalogModel[];
}

export interface ModelIssue extends ModelStatus {
  target: SettingTarget;
  key: string;
  label: string;
}

export interface ModelReview {
  issues: ModelIssue[];
  upgraded: Array<{ target: SettingTarget; key: string; from?: string; to: string }>;
  checked_at: string;
}

/** `catalog.refresh`: the review plus what changed in the list. */
export interface RefreshReport extends ModelReview {
  added: string[];
  removed: string[];
  fetched_at: string;
}

export interface ModelChoice {
  value: string;
  label: string;
}

export interface PublicCatalogModel {
  id: string;
  name?: string | undefined;
  description?: string | undefined;
  best_for?: string | undefined;
  kind?: ModelKind | string | undefined;
  tier?: string | null | undefined;
  order?: number | undefined;
  replacement?: string | null | undefined;
  aliases: string[];
  max_context_length?: number | null | undefined;
  deprecation?: unknown;
  /** The retirement date has passed: calls to it fail, so it is not offered for new choices. */
  retired?: boolean | undefined;
  capabilities: string[];
}

export interface PublicConfig {
  models?:
    | {
        choices?: ModelChoice[] | undefined;
        default_agent_model?: string | undefined;
        chat_default_model?: string | undefined;
        orchestrator_model?: string | undefined;
        large?: string | undefined;
        medium?: string | undefined;
        small?: string | undefined;
        moderation_model?: string | undefined;
        catalog?: PublicCatalogModel[] | undefined;
      }
    | undefined;
  ui?: Record<string, unknown> | undefined;
  catalog?: CatalogMeta | undefined;
}

export interface CleanupTarget {
  id: string;
  title: string;
  description: string;
  group: "activity" | "build" | "knowledge" | "governance" | "deployment" | "platform" | string;
  /** Also deleted in Google Cloud (RAG corpora, Temporal registrations, Tool Service). */
  remote: boolean;
  count: number | null;
  error: string | null;
}

export interface CleanupPreview {
  targets: CleanupTarget[];
  busy: Array<{ kind: string; id: string; title: string }>;
  confirm_phrase: string;
}

export interface CleanupTargetResult {
  ok: boolean;
  removed: number;
  errors: string[];
  seconds: number;
}

export interface CleanupResult {
  results: Record<string, CleanupTargetResult>;
  ok: boolean;
}

export const settingsApi = {
  get: () => get<SettingsResponse>("/api/settings"),
  update: (values: { backend?: Record<string, unknown>; tool_service?: Record<string, unknown> }) =>
    put<SettingsResponse & { changed: { backend: string[]; tool_service: string[] } }>(
      "/api/settings",
      values,
    ),
  reset: (body: { target?: SettingTarget; section?: string; keys?: string[] }) =>
    post<SettingsResponse & { reset: { backend: string[]; tool_service: string[] } }>(
      "/api/settings/reset",
      body,
    ),
  catalog: () => get<ModelCatalog>("/api/settings/models/catalog"),
  refreshModels: () => post<RefreshReport>("/api/settings/models/refresh"),
  reviewModels: (apply = false) =>
    post<ModelReview>(`/api/settings/models/review?apply=${apply ? "true" : "false"}`),
  public: () => get<PublicConfig>("/api/settings/public"),
  cleanupPreview: () => get<CleanupPreview>("/api/settings/cleanup"),
  /** The vault target needs the vault admin token (`X-Vault-Token`). */
  cleanup: (
    body: { confirm: string; targets?: string[]; everything?: boolean },
    vaultToken?: string | null,
  ) =>
    post<CleanupResult>(
      "/api/settings/cleanup",
      body,
      vaultToken ? { headers: { "X-Vault-Token": vaultToken } } : undefined,
    ),
};
