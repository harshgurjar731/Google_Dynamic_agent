/**
 * The constants of the visual builder: step types in palette order, the workflow-name rule, the
 * step cap and an empty definition. MAX_STEPS should agree with the backend's step limit (the
 * `workflow.step_limit` rule defaults to 30).
 */
import type { StepType, WorkflowDefinition } from "@/types";

/** Palette order, which is also the order of the inspector's type list. */
export const STEP_TYPES: StepType[] = [
  "agent",
  "tool",
  "connector",
  "condition",
  "transform",
  "human_review",
];

export const WORKFLOW_NAME_RE = /^[a-z][a-z0-9_]{1,63}$/;

export const MAX_STEPS = 30;

export function emptyDefinition(name: string): WorkflowDefinition {
  return {
    name,
    description: "",
    steps: [],
    entry_step: null,
    input_schema: [],
    variables: {},
    source: "builder",
    ui_layout: {},
  };
}
