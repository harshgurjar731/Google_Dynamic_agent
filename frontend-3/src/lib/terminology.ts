/** The planner's vocabulary for workflow building blocks: label, icon, colours and definition of each. */
import { Cpu, Server, Wrench, Zap, type LucideIcon } from "lucide-react";

export type BuildingBlock = "activity" | "agent_tool" | "agent" | "integration";

export interface BlockIdentity {
  key: BuildingBlock;
  label: string;
  plural: string;
  icon: LucideIcon;
  /** Text colour class. */
  text: string;
  /** Small pill classes. */
  chip: string;
  /** Card / node box classes. */
  box: string;
  definition: string;
  placement: string;
}

export const BLOCK: Record<BuildingBlock, BlockIdentity> = {
  activity: {
    key: "activity",
    label: "Activity",
    plural: "Activities",
    icon: Zap,
    text: "text-pink-400",
    chip: "bg-pink-500/15 text-pink-300 border border-pink-500/30",
    box: "border-pink-500/40 bg-pink-500/5",
    definition: "Deterministic code — the same input always gives the same output. No LLM.",
    placement: "Runs as its own step in the workflow graph.",
  },
  agent_tool: {
    key: "agent_tool",
    label: "Agent tool",
    plural: "Agent tools",
    icon: Wrench,
    text: "text-cyan-400",
    chip: "bg-cyan-500/15 text-cyan-300 border border-cyan-500/30",
    box: "border-cyan-500/40 bg-cyan-500/5",
    definition: "A function an agent can call while it reasons. The agent decides when to use it.",
    placement: "Attached to an agent — never a step in the graph.",
  },
  agent: {
    key: "agent",
    label: "Agent",
    plural: "Agents",
    icon: Cpu,
    text: "text-indigo-400",
    chip: "bg-indigo-500/15 text-indigo-300 border border-indigo-500/30",
    box: "border-indigo-500/40 bg-indigo-500/5",
    definition: "An LLM step: reads its inputs, reasons, may call its tools, and writes a result.",
    placement: "Runs as its own step in the workflow graph.",
  },
  integration: {
    key: "integration",
    label: "Integration",
    plural: "Integrations",
    icon: Server,
    text: "text-emerald-400",
    chip: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
    box: "border-emerald-500/40 bg-emerald-500/5",
    definition: "Reads from or writes to a connected third-party system.",
    placement: "Runs as its own step, through a connector.",
  },
};

/** A DAG step of type "tool" is a standalone activity; the UI never calls it a tool. */
export function blockForMode(mode: string | null | undefined): BlockIdentity {
  switch (mode) {
    case "agent":
      return BLOCK.agent;
    case "connector":
    case "integration":
      return BLOCK.integration;
    case "agent_tool":
      return BLOCK.agent_tool;
    default:
      return BLOCK.activity;
  }
}
