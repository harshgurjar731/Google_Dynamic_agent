/** `/logs/$traceId`: one trace from Cloud Trace. */
import { createFileRoute } from "@tanstack/react-router";

import { observabilityApi } from "@/api/observability";
import { TraceDetailPage } from "@/components/observability/TraceDetailPage";

export const Route = createFileRoute("/logs/$traceId")({
  head: () => ({ meta: [{ title: "Trace — Agentic AI Design Patterns" }] }),
  component: TracePage,
});

function TracePage() {
  const { traceId } = Route.useParams();
  return (
    <TraceDetailPage
      queryKey={["observability", "trace", traceId]}
      load={() => observabilityApi.trace(traceId)}
      crumbs={[{ label: "Logs", to: "/logs" }, { label: traceId.slice(0, 12) }]}
    />
  );
}
