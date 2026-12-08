/**
 * Display names, colours and hints for industry knowledge. The category hints must agree with
 * `knowledge.industry.CATEGORY_VIEWS` in the backend, and the force mapping with its FORCE_LABEL.
 */
import type { IndustryNode } from "@/api/industry";

export const CATEGORY: Record<string, { label: string; tone: string; hint: string }> = {
  regulation: {
    label: "Regulation",
    tone: "bg-red-500/15 text-red-300",
    hint: "Reaches every planning decision and the generated code.",
  },
  business_rule: {
    label: "Business rule",
    tone: "bg-amber-500/15 text-amber-300",
    hint: "Shapes decomposition, design, data flow, agent rules and instructions, and code.",
  },
  risk: {
    label: "Risk",
    tone: "bg-orange-500/15 text-orange-300",
    hint: "Drives guardrails, agent rules, topology and design, and code.",
  },
  standard: {
    label: "Standard",
    tone: "bg-sky-500/15 text-sky-300",
    hint: "Shapes design, data flow, agent tools, connectors and instructions, and code.",
  },
  metric: {
    label: "Metric",
    tone: "bg-violet-500/15 text-violet-300",
    hint: "Shapes design, data flow, agent instructions and code.",
  },
  process: {
    label: "Process",
    tone: "bg-teal-500/15 text-teal-300",
    hint: "Shapes decomposition, design, topology and revisions.",
  },
  definition: {
    label: "Definition",
    tone: "bg-slate-500/15 text-slate-300",
    hint: "Feeds agent instructions, identity and libraries, design, data flow and code.",
  },
};
export const CATEGORY_ORDER = [
  "regulation",
  "business_rule",
  "risk",
  "standard",
  "metric",
  "process",
  "definition",
];

export const FORCE: Record<string, { label: string; tone: string; hint: string }> = {
  must: {
    label: "Mandatory",
    tone: "bg-red-500/15 text-red-300 border-red-500/30",
    hint: "The plan must comply.",
  },
  avoid: {
    label: "Prohibited",
    tone: "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30",
    hint: "The plan must not do this.",
  },
  should: {
    label: "Recommended",
    tone: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    hint: "Follow unless there is a reason not to.",
  },
  may: {
    label: "Info",
    tone: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    hint: "Background the plan can use.",
  },
};
export const FORCE_ORDER = ["must", "avoid", "should", "may"];

/** Anything that is not must/avoid/should is Info, as in the backend. */
export function forceOf(strength: string | null | undefined): string {
  return strength === "must" || strength === "avoid" || strength === "should" ? strength : "may";
}

export const RELATION: Record<string, { label: string; tone: string }> = {
  exact: { label: "this node", tone: "bg-primary/15 text-primary" },
  inherited: { label: "inherited", tone: "bg-muted text-muted-foreground" },
  narrower: { label: "narrower", tone: "bg-sky-500/10 text-sky-300" },
};

export const STATUS_TONE: Record<string, string> = {
  active: "bg-emerald-500/15 text-emerald-300",
  proposed: "bg-amber-500/15 text-amber-300",
  conflicting: "bg-red-500/15 text-red-300",
  retired: "bg-slate-500/15 text-slate-300",
};
export const STATUS_LABEL: Record<string, string> = {
  active: "Approved",
  proposed: "Waiting for review",
  conflicting: "Conflicting",
  retired: "Retired",
};

export const SELECT_CLASS =
  "h-8 rounded-md border border-input bg-background px-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

/** "BFSI › Lending › Mortgage". */
export function nodePath(
  nodes: IndustryNode[] | Map<string, IndustryNode>,
  id: string | null | undefined,
): string {
  if (!id) return "";
  const byId = nodes instanceof Map ? nodes : new Map(nodes.map((n) => [n.id, n]));
  const parts: string[] = [];
  const seen = new Set<string>();
  let cur = byId.get(id);
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id);
    parts.unshift(cur.label);
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined;
  }
  return parts.join(" › ") || id;
}
