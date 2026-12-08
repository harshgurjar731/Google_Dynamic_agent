/**
 * Builds the graph the refine canvas draws: the workflow as it is, or as a previewed proposal
 * would make it, with added, changed and removed steps marked. Removed steps stay as ghosts and
 * every link the proposal cuts is drawn dashed, so before and after read as one picture.
 */
import { stepsToGraph } from "@/components/graph/fromDefinition";
import { layoutGraph } from "@/components/graph/layout";
import type { StepDiffKind, StepFlowEdge, StepFlowNode } from "@/components/graph/types";
import type { ValidationIssue, WorkflowDefinition, WorkflowStep } from "@/types";

function same(a: WorkflowStep, b: WorkflowStep): boolean {
  return (
    JSON.stringify({ ...a, description: a.description ?? null }) ===
    JSON.stringify({ ...b, description: b.description ?? null })
  );
}

export function revisionGraph(
  current: WorkflowDefinition,
  proposal?: WorkflowDefinition | null,
  issues: ValidationIssue[] = [],
): { nodes: StepFlowNode[]; edges: StepFlowEdge[] } {
  if (!proposal) {
    const g = stepsToGraph(current, issues);
    return { nodes: layoutGraph(g.nodes, g.edges, { respectExisting: true }), edges: g.edges };
  }
  const before = new Map(current.steps.map((s) => [s.id, s]));
  const after = new Map(proposal.steps.map((s) => [s.id, s]));
  const removed = current.steps.filter((s) => !after.has(s.id));
  const merged: WorkflowDefinition = {
    ...proposal,
    steps: [...proposal.steps, ...removed],
    ui_layout: { ...(current.ui_layout ?? {}), ...(proposal.ui_layout ?? {}) },
  };
  const g = stepsToGraph(merged, issues);
  const diffOf = (id: string): StepDiffKind | undefined => {
    if (!before.has(id)) return "added";
    if (!after.has(id)) return "removed";
    return same(before.get(id)!, after.get(id)!) ? undefined : "changed";
  };
  const nodes = g.nodes.map((n) => ({ ...n, data: { ...n.data, diff: diffOf(n.id) } }));
  // Links the proposal cuts: present before, missing after.
  const before_g = stepsToGraph(current);
  const afterIds = new Set(
    g.edges.filter((e) => !removed.some((r) => r.id === e.source)).map((e) => e.id),
  );
  const cut = before_g.edges
    .filter((e) => !afterIds.has(e.id))
    .map((e) => ({
      ...e,
      id: `cut:${e.id}`,
      animated: false,
      style: { strokeDasharray: "4 4", opacity: 0.5 },
      data: { ...e.data, removed: true },
    }));
  const edges = [...g.edges.filter((e) => !removed.some((r) => r.id === e.source)), ...cut];
  return { nodes: layoutGraph(nodes, edges, { respectExisting: true }), edges };
}
