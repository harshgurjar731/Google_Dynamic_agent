/** `/tools/$id`: an agent tool's detail page (the shared `ToolDetail`). */
import { createFileRoute } from "@tanstack/react-router";

import { ToolDetail } from "@/components/tools/ToolDetail";

export const Route = createFileRoute("/tools/$id")({
  head: () => ({ meta: [{ title: "Tool Detail — Agentic AI Design Patterns" }] }),
  component: ToolDetailPage,
});

function ToolDetailPage() {
  const { id } = Route.useParams();
  return <ToolDetail id={id} variant="tool" />;
}
