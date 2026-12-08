/** Builds React Flow nodes and edges from a WorkflowDefinition, applying `ui_layout` positions. */
import { MarkerType } from "@xyflow/react";

import type { ValidationIssue, WorkflowDefinition } from "@/types";

import type { StepFlowEdge, StepFlowNode } from "./types";

export function edgeId(source: string, target: string, branch?: string): string {
  return `${source}->${target}${branch ? `:${branch}` : ""}`;
}

export function stepsToGraph(
  definition: Pick<WorkflowDefinition, "steps" | "entry_step" | "ui_layout">,
  issues: ValidationIssue[] = [],
): { nodes: StepFlowNode[]; edges: StepFlowEdge[] } {
  const steps = definition.steps ?? [];
  const entry = definition.entry_step ?? steps[0]?.id ?? null;
  const ids = new Set(steps.map((s) => s.id));
  const nodes: StepFlowNode[] = steps.map((step, i) => {
    const pos = definition.ui_layout?.[step.id];
    return {
      id: step.id,
      type: "step",
      position: pos ? { x: pos.x, y: pos.y } : { x: 0, y: i * 140 },
      data: {
        step,
        isEntry: step.id === entry,
        issues: issues.filter((x) => x.step_id === step.id),
      },
    };
  });
  const edges: StepFlowEdge[] = [];
  const seen = new Set<string>();
  const add = (source: string, target: string, branch?: "true" | "false") => {
    if (!ids.has(target)) return;
    const id = edgeId(source, target, branch);
    if (seen.has(id)) return;
    seen.add(id);
    edges.push({
      id,
      source,
      target,
      type: "smoothstep",
      markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
      ...(branch ? { label: branch === "true" ? "yes" : "no", className: `edge-${branch}` } : {}),
      data: { branch },
    });
  };
  for (const step of steps) {
    if (step.type === "condition") {
      const t = step.config?.["true_step"];
      const f = step.config?.["false_step"];
      if (typeof t === "string" && t) add(step.id, t, "true");
      if (typeof f === "string" && f) add(step.id, f, "false");
    }
    for (const next of step.next_steps ?? []) add(step.id, next);
  }
  return { nodes, edges };
}
