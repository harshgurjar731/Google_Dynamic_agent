/** `/tools`: Tool Lifecycle — the agent tools, pending approval, synthesis as a background run, and bulk delete. */
import { createFileRoute } from "@tanstack/react-router";

import { ToolGallery } from "./workflows.activities.index";

export const Route = createFileRoute("/tools/")({
  head: () => ({ meta: [{ title: "Tool Lifecycle — Agentic AI Design Patterns" }] }),
  component: ToolsPage,
});

function ToolsPage() {
  return (
    <ToolGallery
      purpose="tool"
      eyebrow="Build"
      title="Tool Lifecycle"
      description="The tools agents call: synthesized from a task, tested, approved and versioned. Native and built-in tools ship with the platform."
    />
  );
}
