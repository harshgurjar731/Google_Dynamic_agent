/**
 * `/workflows/new/visual`: the visual builder for a new workflow. With `?copy=<name>` it loads that
 * workflow and starts from a renamed copy (a free `<name>_copy[_N]` name that still matches the
 * workflow-name rule); without it, from an empty definition.
 */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { workflowsApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { ErrorState } from "@/components/ui/ErrorState";
import { emptyDefinition, WORKFLOW_NAME_RE } from "@/components/workflows/builderModel";
import { WorkflowBuilder } from "@/components/workflows/WorkflowBuilder";
import type { WorkflowDefinition } from "@/types";

export const Route = createFileRoute("/workflows/new/visual")({
  head: () => ({ meta: [{ title: "Workflow builder — Agentic AI Design Patterns" }] }),
  validateSearch: (s: Record<string, unknown>): { copy?: string } =>
    typeof s["copy"] === "string" && s["copy"] ? { copy: s["copy"] } : {},
  component: VisualBuilderPage,
});

/** A copy of `source` under a free name, as a builder draft: never deployed, archived or tied to a registry id. */
export function copyOf(source: WorkflowDefinition, taken: Set<string>): WorkflowDefinition {
  const base = source.name.slice(0, 55);
  let name = `${base}_copy`;
  // The base is cut to 55 characters, so `_copy_N` stays within the 64-character name rule.
  for (let i = 2; (taken.has(name) || !WORKFLOW_NAME_RE.test(name)) && i < 1000; i++)
    name = `${base}_copy_${i}`;
  const {
    id: _id,
    is_deployed: _d,
    archived: _a,
    published_hash: _h,
    created_at: _c,
    ...rest
  } = source;
  return {
    ...emptyDefinition(name),
    ...rest,
    name,
    description: source.description
      ? `Copy of ${source.name}: ${source.description}`
      : `Copy of ${source.name}`,
    source: "builder",
  };
}

function VisualBuilderPage() {
  const { copy } = Route.useSearch();
  const source = useQuery({
    queryKey: QK.workflow(copy ?? ""),
    queryFn: () => workflowsApi.get(copy ?? ""),
    enabled: !!copy,
  });
  const names = useQuery({
    queryKey: QK.workflows(true),
    queryFn: () => workflowsApi.list(true),
    enabled: !!copy,
  });

  if (!copy) return <WorkflowBuilder mode="create" initial={emptyDefinition("")} />;
  if (source.isError)
    return (
      <ErrorState
        title={`Could not load ${copy} to copy`}
        error={source.error}
        onRetry={() => void source.refetch()}
      />
    );
  if (!source.data || names.isLoading) {
    return (
      <div className="flex items-center gap-2 p-8 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading {copy}…
      </div>
    );
  }
  const taken = new Set((names.data ?? []).map((w) => w.name));
  return <WorkflowBuilder key={copy} mode="create" initial={copyOf(source.data, taken)} />;
}
