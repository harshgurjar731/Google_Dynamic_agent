/**
 * Process knowledge API. Writes must also invalidate QK.ontology(): processes are ontology concepts.
 */
import { api, del, get, patch, post, postForm, unwrap } from "./client";

const B = "/api/processes";
const e = encodeURIComponent;

export interface ProcessKnowledgeRequest {
  enabled?: boolean | undefined;
  document_ids?: number[] | string[] | undefined;
  guidance?: { mode?: "auto" | "off" | "selected"; item_ids?: number[] } | null | undefined;
  industry?: { mode?: "auto" | "off" } | null | undefined;
}

export interface ProcessCandidate {
  concept_id: string;
  label: string;
  score: number;
  path?: string[] | undefined;
  document_id?: number | null | undefined;
  document_title?: string | null | undefined;
  reason?: string | undefined;
}

export interface ProcessConfig {
  default_enabled: boolean;
  max_kb: number;
  min_score: number;
  template: { id: number | null; name: string | null; version: string | number | null };
  levels: string[];
}

export interface ProcessDocCounts {
  total: number;
  valid: number;
  invalid: number;
  stale: number;
  active_id: number | null;
  active_version: number | null;
}

export interface ProcessUsageCounts {
  agents: number;
  workflows: number;
  last_used: string | null;
}

export interface ProcessConcept {
  id: string;
  label: string;
  scheme_id?: string | undefined;
  parent_id?: string | null | undefined;
  definition?: string | undefined;
  synonyms?: string[] | undefined;
  level_name?: string | undefined;
  domain_id?: string | null | undefined;
  documents?: ProcessDocCounts | undefined;
  usage?: ProcessUsageCounts | undefined;
}

export interface ProcessTree {
  domains: ProcessConcept[];
  processes: ProcessConcept[];
}

export interface IndustryCard {
  id: string;
  label: string;
  definition?: string | undefined;
  domains: number;
  processes: number;
  documents?: number | undefined;
  [key: string]: unknown;
}

export interface ProcessNode extends ProcessConcept {
  path?: Array<{ id: string; label: string }> | undefined;
  children?: ProcessConcept[] | undefined;
  [key: string]: unknown;
}

/** One issue of app/process/validation.py `_issue`. */
export interface ValidationProblem {
  severity: "error" | "warning" | string;
  code: string;
  path: string;
  message: string;
  expected?: string | undefined;
  found?: string | undefined;
  fix?: string | undefined;
}

/** app/process/validation.py `validate` report (public form). */
export interface ValidationReport {
  valid: boolean;
  errors: ValidationProblem[];
  warnings: ValidationProblem[];
  issues: ValidationProblem[];
  summary: string;
  template?:
    | {
        id: number | null;
        name: string | null;
        version?: string | number | null;
        concept_id?: string | null;
        scope_path?: string[];
        inherited?: boolean;
      }
    | undefined;
  stats?: Record<string, number> | undefined;
  classification?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

/** `/processes/fix` and `/processes/draft`: never saved on their own. */
export interface AiFixResult {
  document: unknown;
  report: ValidationReport;
  valid: boolean;
  changes: string[];
  placeholders: string[];
  notes: string;
  attempts?: number | undefined;
}

/** app/process/store.py `to_dict` (content, raw and report only on one document). */
export interface ProcessDocument {
  id: number;
  concept_id: string | null;
  version: number;
  is_active: boolean;
  title: string;
  /** valid | invalid | stale */
  status: string;
  template_id?: number | null | undefined;
  template_version?: number | string | null | undefined;
  source?: string | undefined;
  filename?: string | null | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  summary?: string | undefined;
  error_count?: number | undefined;
  warning_count?: number | undefined;
  stats?: Record<string, number> | undefined;
  content?: unknown;
  raw?: string | undefined;
  report?: ValidationReport | undefined;
  /** Upload responses may add the classification. */
  classification?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

/** `templates._to_dict`; the built-in default has `id: null`. */
export interface ProcessTemplate {
  id: number | null;
  name: string;
  version: number;
  description: string;
  kind: "schema" | "inferred" | string;
  concept_id: string | null;
  is_default: boolean;
  builtin: boolean;
  scope_path: string;
  created_at?: string | null | undefined;
  schema?: Record<string, unknown> | undefined;
  example?: unknown;
}

/** `templates.template_for`: the template that applies at a node and whether it is inherited. */
export interface AppliedTemplate extends ProcessTemplate {
  applies_to: string | null;
  inherited: boolean;
  applies_to_path?: string | undefined;
  own_versions?: ProcessTemplate[] | undefined;
}

/** A node with its own template (`concept_id: null` is the global default). */
export interface TemplateScope {
  concept_id: string | null;
  scope_path: string;
  template: ProcessTemplate;
  documents: number;
}

export interface TemplatePreview {
  kind: "schema" | "inferred";
  schema: Record<string, unknown>;
  example: unknown;
  problems: string[];
  suggested_name: string;
}

export interface ProcessUsageRow {
  document_id?: number | undefined;
  concept_id?: string | undefined;
  subject_type: string;
  subject_id: string;
  subject_name?: string | undefined;
  used_at: string;
}

export interface ProcessResolve {
  scope: string[] | Record<string, unknown>;
  mode: string | null;
  message: string | null;
  candidates: ProcessCandidate[];
  documents: Array<{
    id: number;
    concept_id: string;
    title: string;
    version?: number;
    status?: string;
  }>;
  threshold: number;
}

function fileForm(
  file: File,
  extra: Record<string, string | number | null | undefined> = {},
): FormData {
  const form = new FormData();
  form.append("file", file);
  for (const [k, v] of Object.entries(extra))
    if (v !== undefined && v !== null && v !== "") form.append(k, String(v));
  return form;
}

export const processesApi = {
  config: () => get<ProcessConfig>(`${B}/config`),
  industries: () =>
    get<{ industries: IndustryCard[] }>(`${B}/industries`).then((r) => r.industries ?? []),
  tree: () => get<ProcessTree>(`${B}/tree`),
  node: (id: string) => get<ProcessNode>(`${B}/concepts/${e(id)}`),
  createNode: (body: {
    level: string;
    label: string;
    parent_id?: string | null;
    definition?: string;
    synonyms?: string[];
    id?: string | null;
  }) => post<ProcessConcept>(`${B}/concepts`, body),
  updateNode: (
    id: string,
    body: { label?: string; definition?: string; synonyms?: string[]; domain_id?: string | null },
  ) => patch<ProcessConcept>(`${B}/concepts/${e(id)}`, body),
  deleteNode: (id: string, cascade = false) =>
    del<{ deleted: string }>(`${B}/concepts/${e(id)}`, { params: { cascade } }),

  saveJsonTo: (
    conceptId: string,
    body: {
      content: unknown;
      filename?: string | null;
      source?: string;
      replace_id?: number | null;
      template_id?: number | null;
    },
  ) => post<ProcessDocument>(`${B}/concepts/${e(conceptId)}/documents/json`, body),
  saveJsonUnfiled: (body: {
    content: unknown;
    filename?: string | null;
    source?: string;
    concept_id?: string | null;
    classify_as?: string | null;
    goal?: string | null;
    template_id?: number | null;
  }) => post<ProcessDocument>(`${B}/documents/json`, body),
  upload: (
    file: File,
    opts: {
      concept_id?: string | null;
      template_id?: number | null;
      replace_id?: number | null;
      classify_as?: string | null;
      goal?: string | null;
    } = {},
    onProgress?: (pct: number) => void,
  ) =>
    opts.concept_id
      ? postForm<ProcessDocument>(
          `${B}/concepts/${e(opts.concept_id)}/documents`,
          fileForm(file, { template_id: opts.template_id, replace_id: opts.replace_id }),
          onProgress,
        )
      : postForm<ProcessDocument>(
          `${B}/documents`,
          fileForm(file, {
            template_id: opts.template_id,
            classify_as: opts.classify_as,
            goal: opts.goal,
          }),
          onProgress,
        ),
  validate: (
    file: File,
    opts: {
      concept_id?: string | null;
      template_id?: number | null;
      goal?: string | null;
      classify_as?: string | null;
    } = {},
  ) =>
    postForm<{
      report: ValidationReport;
      template?: ProcessTemplate;
      classification?: unknown;
      [key: string]: unknown;
    }>(`${B}/validate`, fileForm(file, opts)),
  classify: (body: { content?: unknown; goal?: string | null; classify_as?: string | null }) =>
    post<{ classification: Record<string, unknown>; [key: string]: unknown }>(
      `${B}/classify`,
      body,
    ),
  list: (params: { concept_id?: string; unfiled?: boolean } = {}) =>
    get<{ documents: ProcessDocument[]; count: number }>(`${B}/documents`, { params }).then(
      (r) => r.documents ?? [],
    ),
  document: (id: number) => get<ProcessDocument>(`${B}/documents/${id}`),
  activate: (id: number) => post<ProcessDocument>(`${B}/documents/${id}/activate`),
  reupload: (id: number, file: File) =>
    api
      .put<ProcessDocument>(`${B}/documents/${id}`, fileForm(file), {
        headers: { "Content-Type": "multipart/form-data" },
      })
      .then((r) => unwrap(r.data)),
  fileUnder: (id: number, conceptId: string) =>
    post<ProcessDocument>(`${B}/documents/${id}/file`, { concept_id: conceptId }),
  deleteDocument: (id: number, force = false) =>
    del<{ deleted: number }>(`${B}/documents/${id}`, { params: { force } }),
  downloadUrl: (id: number) => `${B}/documents/${id}/download`,

  fix: (body: {
    document_id?: number | null;
    raw?: unknown;
    concept_id?: string | null;
    template_id?: number | null;
    goal?: string | null;
    classify_as?: string | null;
  }) => post<AiFixResult>(`${B}/fix`, body),
  draft: (body: {
    text: string;
    concept_id?: string | null;
    template_id?: number | null;
    classify_as?: string | null;
  }) => post<AiFixResult>(`${B}/draft`, body),

  templates: (params: { concept_id?: string; all?: boolean } = {}) =>
    get<{ templates: ProcessTemplate[] }>(`${B}/templates`, { params }).then(
      (r) => r.templates ?? [],
    ),
  createTemplate: (body: {
    name: string;
    schema: Record<string, unknown>;
    example?: unknown;
    kind?: string;
    description?: string;
    make_default?: boolean;
    concept_id?: string | null;
  }) => post<ProcessTemplate>(`${B}/templates`, body),
  previewTemplate: (file: File) =>
    postForm<TemplatePreview>(`${B}/templates/preview`, fileForm(file)),
  templateScopes: () =>
    get<{ scopes: TemplateScope[] }>(`${B}/templates/scopes`).then((r) => r.scopes ?? []),
  /** `conceptId` "global" is the global default. */
  templateFor: (conceptId: string) => get<AppliedTemplate>(`${B}/templates/for/${e(conceptId)}`),
  templateForDownloadUrl: (conceptId: string, kind = "schema") =>
    `${B}/templates/for/${e(conceptId)}/download?kind=${e(kind)}`,
  template: (id: number | "default") => get<ProcessTemplate>(`${B}/templates/${id}`),
  templateDownloadUrl: (id: number | "default", kind = "schema") =>
    `${B}/templates/${id}/download?kind=${e(kind)}`,
  makeDefault: (id: number) =>
    post<ProcessTemplate & { revalidated: number }>(`${B}/templates/${id}/default`),
  deleteTemplate: (id: number) => del<{ deleted: number }>(`${B}/templates/${id}`),
  clearScope: (conceptId: string) =>
    post<{
      cleared: number;
      revalidated: number;
      now: Pick<
        AppliedTemplate,
        | "id"
        | "name"
        | "version"
        | "concept_id"
        | "scope_path"
        | "builtin"
        | "inherited"
        | "applies_to"
      >;
    }>(`${B}/templates/scope/${e(conceptId)}/clear`),

  usage: (
    params: {
      document_id?: number;
      concept_id?: string;
      subject_type?: string;
      subject_id?: string;
      limit?: number;
    } = {},
  ) =>
    get<{ usage: ProcessUsageRow[]; count: number }>(`${B}/usage`, { params }).then(
      (r) => r.usage ?? [],
    ),
  resolve: (goal: string) => get<ProcessResolve>(`${B}/resolve`, { params: { goal } }),
  importRecommendations: (input: {
    file?: File;
    content?: string;
    domain_id?: string;
    save?: boolean;
  }) => {
    const form = new FormData();
    if (input.file) form.append("file", input.file);
    if (input.content) form.append("content", input.content);
    if (input.domain_id) form.append("domain_id", input.domain_id);
    if (input.save !== undefined) form.append("save", String(input.save));
    return postForm<Record<string, unknown>>(`${B}/recommendations/import`, form);
  },
};
