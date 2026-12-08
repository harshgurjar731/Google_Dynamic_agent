/** The types of the workflow graph. */
import type { Edge, Node } from "@xyflow/react";

import type { ValidationIssue, WorkflowStep } from "@/types";

import type { StepSummary } from "./stepSummary";

/** How a proposed revision changes a step, drawn as a ring and badge. */
export type StepDiffKind = "added" | "changed" | "removed";

export type LayoutDirection = "TB" | "LR";

export interface StepNodeData extends Record<string, unknown> {
  step: WorkflowStep;
  isEntry: boolean;
  issues?: ValidationIssue[] | undefined;
  diff?: StepDiffKind | undefined;
  selected?: boolean | undefined;
  summary?: StepSummary | undefined;
  /** Live run state for an execution view. */
  runState?: string | undefined;
}

export type StepFlowNode = Node<StepNodeData, "step">;
export type StepFlowEdge = Edge<{
  branch?: "true" | "false" | undefined;
  removed?: boolean | undefined;
}>;
