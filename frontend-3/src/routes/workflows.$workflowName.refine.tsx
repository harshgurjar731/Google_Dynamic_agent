/**
 * `/workflows/$workflowName/refine`: refine a saved workflow with AI or direct edits, through
 * revisions. With `?execution=<id>` it opens from a failed run that the first change should fix.
 * The workflow's card is the header.
 */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { isAxiosError } from "axios";
import { ChevronLeft, Loader2, Lock, Workflow } from "lucide-react";

import { workflowsApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { RefineWorkspace } from "@/components/workflows/refine/RefineWorkspace";
import { WorkflowCard } from "@/components/workflows/WorkflowCard";
import { useCan } from "@/lib/auth";

export const Route = createFileRoute("/workflows/$workflowName/refine")({
  head: ({ params }) => ({
    meta: [{ title: `Refine ${params.workflowName} — Agentic AI Design Patterns` }],
  }),
  validateSearch: (s: Record<string, unknown>): { execution?: string } =>
    typeof s["execution"] === "string" && s["execution"] ? { execution: s["execution"] } : {},
  component: RefineWorkflowPage,
});

function RefineWorkflowPage() {
  const { workflowName } = Route.useParams();
  const { execution } = Route.useSearch();
  const can = useCan();
  const q = useQuery({
    queryKey: QK.workflow(workflowName),
    queryFn: () => workflowsApi.get(workflowName),
  });

  if (!can("workflows.manage")) {
    return (
      <EmptyState
        icon={<Lock />}
        title="You cannot refine workflows"
        description="Refining needs the workflows.manage permission."
      />
    );
  }
  if (q.isLoading) {
    return (
      <div className="flex items-center gap-2 p-8 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading {workflowName}…
      </div>
    );
  }
  if (q.isError && !(isAxiosError(q.error) && q.error.response?.status === 404)) {
    return (
      <ErrorState
        title={`Could not load ${workflowName}`}
        error={q.error}
        onRetry={() => void q.refetch()}
      />
    );
  }
  if (!q.data) {
    return (
      <EmptyState
        icon={<Workflow />}
        title={`No workflow named ${workflowName}`}
        action={
          <Button asChild variant="outline">
            <Link to="/workflows">Back to workflows</Link>
          </Button>
        }
      />
    );
  }
  return (
    <div className="space-y-4">
      <Link
        to="/workflows/$workflowName"
        params={{ workflowName }}
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> {workflowName}
      </Link>
      <WorkflowCard workflow={q.data} className="max-w-xl" />
      <RefineWorkspace
        name={workflowName}
        {...(execution ? { executionId: execution } : {})}
        origin="editor"
      />
    </div>
  );
}
