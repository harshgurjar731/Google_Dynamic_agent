/**
 * `/logs/execution/$executionId`: a workflow execution's trace, addressed by execution id (the
 * backend derives the trace id from it deterministically). Linked from the run pages.
 */
import { createFileRoute } from "@tanstack/react-router";

import { observabilityApi } from "@/api/observability";
import { TraceDetailPage } from "@/components/observability/TraceDetailPage";

export const Route = createFileRoute("/logs/execution/$executionId")({
  head: () => ({ meta: [{ title: "Execution Trace — Agentic AI Design Patterns" }] }),
  component: ExecutionTracePage,
});

function ExecutionTracePage() {
  const { executionId } = Route.useParams();
  return (
    <TraceDetailPage
      queryKey={["observability", "execution", executionId]}
      load={() => observabilityApi.executionTrace(executionId)}
      crumbs={[{ label: "Logs", to: "/logs" }, { label: `Execution ${executionId.slice(0, 12)}` }]}
      executionId={executionId}
    />
  );
}
