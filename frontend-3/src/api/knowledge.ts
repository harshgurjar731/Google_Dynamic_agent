/** Knowledge: guidance and reference items, sources, retrieval, feedback, and the human review inbox. */
import { del, get, post, postForm, put } from "./client";

const e = encodeURIComponent;

export type KnowledgeKind = "guidance" | "reference" | string;
export type KnowledgeStatus = "proposed" | "active" | "retired" | "conflicting" | string;

export interface KnowledgeItem {
  id: number;
  kind: KnowledgeKind;
  category?: string | null | undefined;
  concept_id?: string | null | undefined;
  concept_label?: string | null | undefined;
  title: string;
  body: string;
  tags?: string[] | undefined;
  audience?: string | null | undefined;
  subject?: string | undefined;
  strength?: string | null | undefined;
  conditions?: Array<Record<string, unknown>> | undefined;
  effect?: Record<string, unknown> | null | undefined;
  layers?: string[] | undefined;
  rationale?: string | null | undefined;
  status: KnowledgeStatus;
  confidence?: number | null | undefined;
  as_of?: string | null | undefined;
  source_id?: number | null | undefined;
  source_title?: string | null | undefined;
  helpful?: number | undefined;
  unhelpful?: number | undefined;
  origin?: string | null | undefined;
  jurisdiction?: string | null | undefined;
  /** How builds that used the item ended. */
  stats?: { used: number; accepted_builds: number; rolled_back_builds: number } | undefined;
  created_at?: string | undefined;
  updated_at?: string | undefined;
}

export type KnowledgeItemInput = Partial<Omit<KnowledgeItem, "id">> & {
  title: string;
  body: string;
};

export interface KnowledgeSource {
  id: number;
  title: string;
  source_type?: string | null | undefined;
  filename?: string | null | undefined;
  url?: string | null | undefined;
  concept_id?: string | null | undefined;
  library_id?: string | null | undefined;
  purpose?: string | undefined;
  status?: string | undefined;
  message?: string | undefined;
  item_count?: number | undefined;
  created_at?: string | null | undefined;
}

export interface KnowledgeDistillResult {
  source_id: number;
  created: number;
  skipped_duplicates?: number | undefined;
  duplicates?: unknown[] | undefined;
  conflicts?: unknown[] | undefined;
  notes?: string[] | undefined;
  item_ids?: number[] | undefined;
}

export interface KnowledgeVocabulary {
  kinds: string[];
  reference_categories: string[];
  guidance_categories?: string[] | undefined;
  subjects?: string[] | undefined;
  auto_approve?: boolean | undefined;
  statuses?: string[] | undefined;
  strengths?: string[] | undefined;
  layers?: string[] | undefined;
  audiences?: string[] | undefined;
  [key: string]: unknown;
}

export interface RetrievedPack {
  items: KnowledgeItem[];
  /** View name → the ids of the items it receives. */
  views: Record<string, number[]>;
  /** View name → the exact block a build receives. */
  rendered: Record<string, string>;
  embedding_used: boolean;
}

export type KnowledgeFeedbackRow = KnowledgeItem;

export interface ReviewItem {
  id: number;
  execution_id: string;
  workflow_name?: string | null | undefined;
  step_id: string;
  /** local | temporal | monitor: who wakes when the review is decided. */
  engine?: string | undefined;
  status: "pending" | "approved" | "edited" | "rejected" | "expired" | string;
  title?: string | null | undefined;
  instructions?: string | null | undefined;
  reviewer_role?: string | null | undefined;
  payload?: unknown;
  /** Field keys a reviewer may correct; empty means any. */
  editable: string[];
  comment?: string | null | undefined;
  edits?: Record<string, unknown> | null | undefined;
  decided_by?: string | null | undefined;
  sla_seconds?: number | null | undefined;
  created_at: string;
  decided_at?: string | null | undefined;
}

export type ReviewDecision = "approve" | "edit" | "reject";

export const knowledgeApi = {
  items: (
    params: {
      kind?: string;
      status?: string;
      category?: string;
      concept_id?: string;
      source_id?: number;
      limit?: number;
    } = {},
  ) => get<{ items: KnowledgeItem[]; count: number }>("/api/knowledge/items", { params }),
  item: (id: number) => get<KnowledgeItem>(`/api/knowledge/items/${id}`),
  create: (body: KnowledgeItemInput) => post<KnowledgeItem>("/api/knowledge/items", body),
  update: (id: number, body: Partial<KnowledgeItemInput>) =>
    put<KnowledgeItem>(`/api/knowledge/items/${id}`, body),
  remove: (id: number) => del<{ deleted: number }>(`/api/knowledge/items/${id}`),
  setStatus: (ids: number[], status: string) =>
    post<{ updated: number }>("/api/knowledge/items/status", { ids, status }),
  counts: () =>
    get<{ counts: Record<string, Record<string, number>>; [key: string]: unknown }>(
      "/api/knowledge/counts",
    ),
  vocabulary: () => get<KnowledgeVocabulary>("/api/knowledge/vocabulary"),
  sources: () => get<{ sources: KnowledgeSource[]; count: number }>("/api/knowledge/sources"),
  addSource: (
    input: {
      file?: File;
      url?: string;
      text?: string;
      title?: string;
      concept_id?: string;
      library_id?: string;
      auto_approve?: boolean;
    },
    onProgress?: (pct: number) => void,
  ) => {
    const form = new FormData();
    if (input.file) form.append("file", input.file);
    for (const k of ["url", "text", "title", "concept_id", "library_id"] as const) {
      const v = input[k];
      if (v) form.append(k, v);
    }
    if (input.auto_approve !== undefined) form.append("auto_approve", String(input.auto_approve));
    return postForm<KnowledgeDistillResult>("/api/knowledge/sources", form, onProgress);
  },
  redistill: (sourceId: number) =>
    post<KnowledgeDistillResult>(`/api/knowledge/sources/${sourceId}/distill`),
  /** `items` true also deletes the items distilled from the source. */
  removeSource: (sourceId: number, items = true) =>
    del<{ deleted: number }>(`/api/knowledge/sources/${sourceId}`, { params: { items } }),
  retrieve: (body: {
    goal?: string;
    concept_ids?: string[];
    facts?: Record<string, unknown>;
    subject?: string | null;
    include_proposed?: boolean;
  }) => post<RetrievedPack>("/api/knowledge/retrieve", body),
  feedback: () =>
    get<{ items: KnowledgeFeedbackRow[]; count: number; rollback_threshold?: number }>(
      "/api/knowledge/feedback",
    ),
  embedMissing: () => post<{ embedded: number }>("/api/knowledge/embed"),
  uploadRecommendations: (input: {
    file?: File;
    content?: string;
    domain_id?: string;
    save?: boolean;
  }) => {
    const form = new FormData();
    if (input.file) form.append("file", input.file);
    if (input.content) form.append("content", input.content);
    if (input.domain_id) form.append("domain_id", input.domain_id);
    form.append("save", String(input.save ?? true));
    return postForm<Record<string, unknown>>("/api/processes/recommendations/import", form);
  },
  previewRecommendations: (input: { file?: File; content?: string; domain_id?: string }) =>
    knowledgeApi.uploadRecommendations({ ...input, save: false }),
  missing: (document: Record<string, unknown>) =>
    post<{ missing: string[]; [key: string]: unknown }>("/api/processes/recommendations/missing", {
      document,
    }),
};

export const reviewsApi = {
  list: (status = "pending", executionId?: string) =>
    get<{ reviews: ReviewItem[]; count: number }>("/api/reviews", {
      params: {
        ...(status ? { status } : {}),
        ...(executionId ? { execution_id: executionId } : {}),
      },
    }).then((r) => r.reviews ?? []),
  get: (id: number | string) => get<ReviewItem>(`/api/reviews/${e(String(id))}`),
  decide: (
    id: number | string,
    body: {
      decision: ReviewDecision;
      comment?: string;
      edits?: Record<string, unknown>;
      decided_by?: string;
    },
  ) => post<ReviewItem>(`/api/reviews/${e(String(id))}/decision`, body),
};
