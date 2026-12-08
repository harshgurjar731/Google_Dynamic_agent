/** The Industry knowledge API (`/api/industry-knowledge`). */
import { del, get, post, postForm, put } from "./client";
import type { KnowledgeItem } from "./knowledge";

const B = "/api/industry-knowledge";
const e = encodeURIComponent;

export interface IndustryCategory {
  id: string;
  label: string;
  views: string[];
}

export type IndustryForce = "must" | "avoid" | "should" | "may";
export type IndustryRelation = "exact" | "inherited" | "narrower";

export interface IndustryItem extends KnowledgeItem {
  jurisdiction?: string | null | undefined;
  path?: string[] | undefined;
  level?: string | undefined;
  relation?: IndustryRelation | undefined;
  source_page?: number | null | undefined;
}

export interface IndustryNode {
  id: string;
  label: string;
  level: string;
  parent_id?: string | null | undefined;
  path?: string[] | undefined;
  /** Items on this node by status, plus approved items on the nodes below it. */
  counts: {
    active: number;
    proposed: number;
    conflicting: number;
    retired: number;
    approved_below: number;
  };
}

export interface IndustryConfig {
  settings: {
    mode: string;
    pack_size: number;
    view_size: number;
    body_chars: number;
    include_narrower: boolean;
    jurisdictions: string[];
    in_codegen: boolean;
    code_items: number;
    auto_approve: boolean;
    source_max_mb: number;
    max_excerpts: number;
  };
  categories: IndustryCategory[];
  forces: Array<{ id: IndustryForce; label: string }>;
  statuses?: string[] | undefined;
  what_to_upload?:
    | {
        accepted: string[];
        elsewhere: Array<{ kind: string; where: string; path?: string; why: string }>;
        formats: string[];
        max_mb: number;
        max_excerpts: number;
      }
    | undefined;
  [key: string]: unknown;
}

export interface IndustrySource {
  id: number;
  title: string;
  source_type?: string | null | undefined;
  filename?: string | null | undefined;
  url?: string | null | undefined;
  concept_id?: string | null | undefined;
  status?: string | undefined;
  message?: string | undefined;
  item_count?: number | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
}

export interface IndustryDistillResult {
  source_id: number;
  created: number;
  skipped_duplicates?: number | undefined;
  notes?: string[] | undefined;
  item_ids?: number[] | undefined;
  /** True when a structured pack was imported exactly. */
  pack?: boolean | undefined;
  [key: string]: unknown;
}

export interface IndustryCodeItem {
  id: string | number;
  title: string;
  body: string;
  strength?: string | null | undefined;
}

/** Mirrors POST /api/industry-knowledge/preview. */
export interface IndustryPreview {
  /** The matched scope when no node was given; null when a node was. */
  scope: {
    domains: Array<{ id: string; label?: string | null; score?: number }>;
    concepts?: unknown[];
    scoped: boolean;
  } | null;
  concept_ids: string[];
  pack: {
    enabled?: boolean | null;
    mode?: string | null;
    message?: string | null;
    domains?: Array<{ id: string; path?: string }> | null;
    items: Array<{
      ref: string;
      title: string;
      category?: string | null;
      force: string;
      path?: string | null;
      relation?: string | null;
      score?: number | null;
    }>;
  };
  /** The exact block each planning decision receives, by view name. */
  planning: Record<string, string>;
  code_items: Array<Record<string, unknown>>;
  code_text: string;
}

export interface IndustryUsageRow {
  id: number;
  subject_type: string;
  subject_id: string;
  subject_name?: string | null | undefined;
  layer?: string | null | undefined;
  element?: string | null | undefined;
  how?: string | null | undefined;
  created_at?: string | null | undefined;
}

export interface IndustryItemInput {
  concept_id: string;
  title: string;
  body: string;
  category?: string | undefined;
  strength?: string | null | undefined;
  jurisdiction?: string | null | undefined;
  as_of?: string | null | undefined;
  tags?: string[] | undefined;
  status?: string | undefined;
  source_page?: number | null | undefined;
}

export const industryApi = {
  config: () => get<IndustryConfig>(`${B}/config`),
  tree: () =>
    get<{ nodes: IndustryNode[]; totals: Record<string, number>; sources: number }>(`${B}/tree`),
  items: (
    params: {
      node?: string;
      inherit?: boolean;
      below?: boolean;
      status?: string;
      category?: string;
    } = {},
  ) =>
    get<{ items: IndustryItem[]; count: number; node?: { id: string; path?: string[] } }>(
      `${B}/items`,
      { params },
    ),
  create: (body: IndustryItemInput) => post<IndustryItem>(`${B}/items`, body),
  update: (id: string | number, body: Partial<IndustryItemInput>) =>
    put<IndustryItem>(`${B}/items/${e(String(id))}`, body),
  remove: (id: string | number) => del<{ deleted: string | number }>(`${B}/items/${e(String(id))}`),
  setStatus: (ids: number[], status: string, rationale?: string) =>
    post<{ changed: number; skipped: number; status: string }>(`${B}/items/status`, {
      ids,
      status,
      ...(rationale ? { rationale } : {}),
    }),
  usage: (id: string | number) =>
    get<{ usage: IndustryUsageRow[]; count: number }>(`${B}/items/${e(String(id))}/usage`),
  sources: () => get<{ sources: IndustrySource[]; count: number }>(`${B}/sources`),
  addSource: (
    input: {
      concept_id: string;
      file?: File;
      url?: string;
      text?: string;
      title?: string;
      jurisdiction?: string;
    },
    onProgress?: (pct: number) => void,
  ) => {
    const form = new FormData();
    form.append("concept_id", input.concept_id);
    if (input.file) form.append("file", input.file);
    if (input.url) form.append("url", input.url);
    if (input.text) form.append("text", input.text);
    if (input.title) form.append("title", input.title);
    if (input.jurisdiction) form.append("jurisdiction", input.jurisdiction);
    return postForm<IndustryDistillResult>(`${B}/sources`, form, onProgress);
  },
  redistill: (sourceId: string | number, jurisdiction?: string) =>
    post<IndustryDistillResult>(`${B}/sources/${e(String(sourceId))}/distill`, undefined, {
      params: jurisdiction ? { jurisdiction } : {},
    }),
  removeSource: (sourceId: string | number, items = true) =>
    del<{ deleted: string | number }>(`${B}/sources/${e(String(sourceId))}`, { params: { items } }),
  preview: (body: {
    goal?: string;
    concept_ids?: string[];
    process_text?: string;
    code_text?: string;
  }) => post<IndustryPreview>(`${B}/preview`, body),
  /** Downloaded through downloadFrom (keeps auth headers), so only the URL is built here. */
  templateUrl: (format: "csv" | "json" | "xlsx" | string = "csv", node?: string) =>
    `${B}/template?format=${e(format)}${node ? `&node=${e(node)}` : ""}`,
};
