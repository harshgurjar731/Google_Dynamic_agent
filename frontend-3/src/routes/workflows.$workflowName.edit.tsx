/**
 * `/workflows/$workflowName/edit`: edit a saved workflow in the visual builder. Needs
 * `workflows.manage`; the builder saves through `PUT /api/workflows/{name}`.
 */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { isAxiosError } from "axios";
import { Loader2, Lock, Workflow } from "lucide-react";

import { workflowsApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { WorkflowBuilder } from "@/components/workflows/WorkflowBuilder";
import { useCan } from "@/lib/auth";

export const Route = createFileRoute("/workflows/$workflowName/edit")({
  head: ({ params }) => ({
    meta: [{ title: `Edit ${params.workflowName} — Agentic AI Design Patterns` }],
  }),
  component: EditWorkflowPage,
});

function EditWorkflowPage() {
  const { workflowName } = Route.useParams();
  const can = useCan();
  const q = useQuery({
    queryKey: QK.workflow(workflowName),
    queryFn: () => workflowsApi.get(workflowName),
  });

  if (!can("workflows.manage")) {
    return (
      <EmptyState
        icon={<Lock />}
        title="You cannot edit workflows"
        description="Editing needs the workflows.manage permission. Ask an administrator for a role that has it."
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
        description="It may have been renamed or deleted."
        action={
          <Button asChild variant="outline">
            <Link to="/workflows">Back to workflows</Link>
          </Button>
        }
      />
    );
  }
  return <WorkflowBuilder key={workflowName} mode="edit" initial={q.data} />;
}
