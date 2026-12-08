/** Workflow revisions: propose, apply, discard, suggestions, versions, restore and undo. */
import { get, post } from "./client";
import type {
  ApplyRevisionResult,
  ProposeRevisionRequest,
  RestoreVersionResult,
  RevisionSuggestion,
  WorkflowDefinition,
  WorkflowRevision,
  WorkflowVersion,
  WorkflowVersionList,
} from "@/types";

const e = encodeURIComponent;
const base = (name: string) => `/api/workflows/${e(name)}`;

export const revisionsApi = {
  list: (name: string) =>
    get<{ revisions: WorkflowRevision[] } | WorkflowRevision[]>(`${base(name)}/revisions`).then(
      (r) => (Array.isArray(r) ? r : (r.revisions ?? [])),
    ),
  get: (name: string, id: string) => get<WorkflowRevision>(`${base(name)}/revisions/${e(id)}`),
  propose: (name: string, body: ProposeRevisionRequest) =>
    post<WorkflowRevision>(`${base(name)}/revisions`, body),
  /** Can answer 409 when the workflow changed since the proposal. */
  apply: (name: string, id: string, allowErrors = false) =>
    post<ApplyRevisionResult>(`${base(name)}/revisions/${e(id)}/apply`, {
      allow_errors: allowErrors,
    }),
  discard: (name: string, id: string) =>
    post<WorkflowRevision>(`${base(name)}/revisions/${e(id)}/discard`),
  suggestions: (name: string) =>
    get<{ suggestions: RevisionSuggestion[] } | RevisionSuggestion[]>(
      `${base(name)}/revision-suggestions`,
    ).then((r) => (Array.isArray(r) ? r : (r.suggestions ?? []))),
  versions: (name: string) => get<WorkflowVersionList>(`${base(name)}/versions`),
  version: (name: string, n: number) =>
    get<WorkflowVersion & { definition: WorkflowDefinition }>(`${base(name)}/versions/${n}`),
  restore: (name: string, n: number) =>
    post<RestoreVersionResult>(`${base(name)}/versions/${n}/restore`),
  undo: (name: string) => post<RestoreVersionResult>(`${base(name)}/undo`),
};
