/**
 * One accent per graph tone, wired to the theme tokens, so the canvas, minimap, legend and
 * inspector agree on colours. Node-kind metadata for the Catalog graph views.
 */
export type GraphTone =
  | "primary"
  | "domain"
  | "process"
  | "agent"
  | "tool"
  | "workflow"
  | "library"
  | "connector"
  | "knowledge"
  | "muted";

export const TONE_VAR: Record<GraphTone, string> = {
  primary: "var(--primary)",
  domain: "var(--chart-3)",
  process: "var(--chart-4)",
  agent: "var(--chart-2)",
  tool: "oklch(0.72 0.13 200)",
  workflow: "var(--chart-5)",
  library: "var(--chart-1)",
  connector: "oklch(0.7 0.12 120)",
  knowledge: "oklch(0.75 0.12 340)",
  muted: "var(--muted-foreground)",
};

export interface KindInfo {
  label: string;
  tone: GraphTone;
  /** Hierarchy level used by the layered layout (lower = higher up). */
  rank: number;
}

export const KIND_META: Record<string, KindInfo> = {
  industry: { label: "Industry", tone: "domain", rank: 0 },
  domain: { label: "Domain", tone: "domain", rank: 1 },
  subdomain: { label: "Subdomain", tone: "domain", rank: 2 },
  process: { label: "Process", tone: "process", rank: 3 },
  subprocess: { label: "Subprocess", tone: "process", rank: 4 },
  capability: { label: "Capability", tone: "primary", rank: 3 },
  data_class: { label: "Data class", tone: "primary", rank: 3 },
  agent_tier: { label: "Agent tier", tone: "muted", rank: 3 },
  agent_type: { label: "Agent type", tone: "muted", rank: 3 },
  agent_pattern: { label: "Agent pattern", tone: "muted", rank: 3 },
  concept: { label: "Concept", tone: "muted", rank: 3 },
  workflow: { label: "Workflow", tone: "workflow", rank: 5 },
  agent: { label: "Agent", tone: "agent", rank: 6 },
  tool: { label: "Tool", tone: "tool", rank: 7 },
  connector: { label: "Connector", tone: "connector", rank: 7 },
  library: { label: "Library", tone: "library", rank: 7 },
  process_document: { label: "Process document", tone: "process", rank: 5 },
  knowledge: { label: "Knowledge", tone: "knowledge", rank: 5 },
};

export const KIND_ORDER = Object.keys(KIND_META);

export function kindColor(kind: string): string {
  return TONE_VAR[KIND_META[kind]?.tone ?? "muted"];
}

export function kindLabel(kind: string): string {
  return KIND_META[kind]?.label ?? kind.replace(/_/g, " ");
}
