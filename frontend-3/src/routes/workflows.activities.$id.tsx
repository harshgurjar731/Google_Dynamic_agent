/** `/workflows/activities/$id`: an activity's detail page (the shared `ToolDetail`). Activities are Tool Service records with purpose "activity". */
import { createFileRoute } from "@tanstack/react-router";

import { ToolDetail } from "@/components/tools/ToolDetail";

export const Route = createFileRoute("/workflows/activities/$id")({
  head: () => ({ meta: [{ title: "Activity Detail — Agentic AI Design Patterns" }] }),
  component: ActivityDetailPage,
});

function ActivityDetailPage() {
  const { id } = Route.useParams();
  return <ToolDetail id={id} variant="activity" />;
}
