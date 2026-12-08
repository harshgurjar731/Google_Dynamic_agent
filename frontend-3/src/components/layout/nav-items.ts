/**
 * The navigation model: built-in pages and their texts, nav groups, locked items, and the
 * saved-layout parser/serializer (Settings → Layout → Navigation menu). Sections are fixed;
 * the saved order applies only within each one.
 */
import {
  Activity,
  BookOpen,
  Bot,
  Boxes,
  Building2,
  Database,
  FileStack,
  GitBranch,
  HeartPulse,
  Library,
  MessageSquare,
  Network,
  Plug,
  ScrollText,
  Server,
  Settings,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Workflow,
  Wrench,
  Zap,
  type LucideIcon,
} from "lucide-react";

export type NavGroupId = "build" | "integrations" | "govern" | "knowledge" | "system";

export interface NavGroup {
  id: NavGroupId;
  label: string;
}

export const NAV_GROUPS: NavGroup[] = [
  { id: "build", label: "Build" },
  { id: "integrations", label: "Integrations" },
  { id: "govern", label: "Govern" },
  { id: "knowledge", label: "Knowledge" },
  { id: "system", label: "System" },
];

export interface NavItem {
  /** Stable key, also the feature id for text overrides. */
  id: string;
  to: string;
  label: string;
  icon: LucideIcon;
  group: NavGroupId;
  /** Page heading. */
  title: string;
  description: string;
  /** Browser tab name. */
  tab: string;
}

export const NAV_ITEMS: NavItem[] = [
  {
    id: "orchestrator",
    to: "/",
    label: "Orchestrator",
    icon: Sparkles,
    group: "build",
    title: "Describe your goal. We design the agent.",
    description: "Say what you need; the orchestrator designs, equips and runs an agent for it.",
    tab: "Orchestrator",
  },
  {
    id: "playground",
    to: "/playground",
    label: "Playground",
    icon: MessageSquare,
    group: "build",
    title: "Playground",
    description: "Chat with a model or one of your agents, with attachments and live tool calls.",
    tab: "Playground",
  },
  {
    id: "agents",
    to: "/agents",
    label: "Agent Studio",
    icon: Bot,
    group: "build",
    title: "Agent Studio",
    description:
      "Create, tune and evaluate agents: model, instructions, tools, knowledge, rules and guardrails.",
    tab: "Agents",
  },
  {
    id: "tools",
    to: "/tools",
    label: "Tool Lifecycle",
    icon: Wrench,
    group: "build",
    title: "Tool Lifecycle",
    description:
      "Synthesize tools from a description, verify them in the sandbox, approve and version them.",
    tab: "Tools",
  },
  {
    id: "workflows",
    to: "/workflows",
    label: "Workflows",
    icon: Workflow,
    group: "build",
    title: "Workflows",
    description:
      "Plan workflows with AI or build them visually. Publishing compiles the workflow and registers it with the workflow worker.",
    tab: "Workflows",
  },
  {
    id: "activities",
    to: "/workflows/activities",
    label: "Activity Gallery",
    icon: Zap,
    group: "build",
    title: "Activity Gallery",
    description: "Deterministic code steps — the same input always gives the same output. No LLM.",
    tab: "Activities",
  },
  {
    id: "connectors",
    to: "/connectors",
    label: "Connector Registry",
    icon: Plug,
    group: "integrations",
    title: "Connector Registry",
    description: "Manage MCP connectors registered with the platform.",
    tab: "Connectors",
  },
  {
    id: "mcp",
    to: "/mcp",
    label: "MCP Servers",
    icon: Boxes,
    group: "integrations",
    title: "MCP Servers",
    description:
      "Servers the tool service talks to directly: connect, inspect and call their tools.",
    tab: "MCP servers",
  },
  {
    id: "databases",
    to: "/databases",
    label: "Databases",
    icon: Database,
    group: "integrations",
    title: "Databases",
    description:
      "Your own databases, connected once: agents query them, workflow steps run saved SQL on them.",
    tab: "Databases",
  },
  {
    id: "remote-servers",
    to: "/remote-servers",
    label: "Remote Servers",
    icon: Server,
    group: "integrations",
    title: "Remote Servers",
    description:
      "Machines that receive tools and workflow packages: test, deploy, build and run them remotely.",
    tab: "Remote servers",
  },
  {
    id: "rules",
    to: "/rules",
    label: "Rules & Gates",
    icon: ShieldCheck,
    group: "govern",
    title: "Rules & Gates",
    description:
      "Checks that agents and workflows must pass: block, warn or repair, with every verdict recorded.",
    tab: "Rules",
  },
  {
    id: "reviews",
    to: "/reviews",
    label: "Human reviews",
    icon: UserCheck,
    group: "govern",
    title: "Human reviews",
    description:
      "Workflow steps waiting for a person: approve, reject or edit before the run continues.",
    tab: "Reviews",
  },
  {
    id: "logs",
    to: "/logs",
    label: "Logs & Traces",
    icon: ScrollText,
    group: "govern",
    title: "Logs & Traces",
    description:
      "Every agent call, tool run and workflow step is traced to Cloud Trace and searchable here.",
    tab: "Logs",
  },
  {
    id: "ontology",
    to: "/ontology",
    label: "Catalog",
    icon: Network,
    group: "knowledge",
    title: "Catalog",
    description:
      "The shared vocabulary: domains, capabilities and concepts that agents, tools and workflows are filed under.",
    tab: "Catalog",
  },
  {
    id: "processes",
    to: "/processes",
    label: "Processes",
    icon: GitBranch,
    group: "knowledge",
    title: "Processes",
    description:
      "How your organisation works, as structured process documents that guide planning and agents.",
    tab: "Processes",
  },
  {
    id: "industry-knowledge",
    to: "/industry-knowledge",
    label: "Industry knowledge",
    icon: Building2,
    group: "knowledge",
    title: "Industry knowledge",
    description:
      "Regulations, standards and practices per industry, applied when workflows and code are built.",
    tab: "Industry knowledge",
  },
  {
    id: "knowledge",
    to: "/knowledge",
    label: "Knowledge",
    icon: BookOpen,
    group: "knowledge",
    title: "Knowledge",
    description:
      "Build guidance distilled from your documents, reviewed by people before it shapes new builds.",
    tab: "Knowledge",
  },
  {
    id: "libraries",
    to: "/libraries",
    label: "Libraries",
    icon: Library,
    group: "knowledge",
    title: "Libraries",
    description: "Document libraries for retrieval and the knowledge graph.",
    tab: "Libraries",
  },
  {
    id: "settings",
    to: "/settings",
    label: "Settings",
    icon: Settings,
    group: "system",
    title: "Settings",
    description: "Models, limits, safety, vault, frontend and design, and cleanup.",
    tab: "Settings",
  },
  {
    id: "health",
    to: "/health",
    label: "System health",
    icon: HeartPulse,
    group: "system",
    title: "System health",
    description: "Every service the platform depends on, as it answered just now.",
    tab: "Health",
  },
];

/** Items that cannot be hidden (the way back to the layout editor). */
export const LOCKED_NAV = new Set(["settings"]);

export const TEXT_FIELDS = ["label", "title", "description", "tab"] as const;
export type TextField = (typeof TEXT_FIELDS)[number];
export type FeatureTextOverride = Partial<Record<TextField, string>>;

export interface NavLayout {
  order: Record<NavGroupId, string[]>;
  hidden: string[];
  texts: Record<string, FeatureTextOverride>;
}

export const EMPTY_LAYOUT: NavLayout = {
  order: { build: [], integrations: [], govern: [], knowledge: [], system: [] },
  hidden: [],
  texts: {},
};

const KNOWN = new Set(NAV_ITEMS.map((i) => i.id));

export function parseNavLayout(json: string | null | undefined): NavLayout {
  if (!json || typeof json !== "string") return EMPTY_LAYOUT;
  try {
    const raw = JSON.parse(json) as Record<string, unknown>;
    const order = { ...EMPTY_LAYOUT.order };
    const rawOrder = raw["order"];
    if (rawOrder && typeof rawOrder === "object" && !Array.isArray(rawOrder)) {
      for (const g of NAV_GROUPS) {
        const list = (rawOrder as Record<string, unknown>)[g.id];
        if (Array.isArray(list))
          order[g.id] = list.filter((x): x is string => typeof x === "string" && KNOWN.has(x));
      }
    } else if (Array.isArray(rawOrder)) {
      // A flat order: split it by each item's own group.
      for (const id of rawOrder) {
        const item = NAV_ITEMS.find((i) => i.id === id);
        if (item) order[item.group] = [...order[item.group], item.id];
      }
    }
    const hidden = Array.isArray(raw["hidden"])
      ? (raw["hidden"] as unknown[]).filter(
          (x): x is string => typeof x === "string" && KNOWN.has(x) && !LOCKED_NAV.has(x),
        )
      : [];
    const texts: Record<string, FeatureTextOverride> = {};
    const rawTexts = raw["texts"];
    if (rawTexts && typeof rawTexts === "object") {
      for (const [id, val] of Object.entries(rawTexts as Record<string, unknown>)) {
        if (!KNOWN.has(id) || !val || typeof val !== "object") continue;
        const t: FeatureTextOverride = {};
        for (const f of TEXT_FIELDS) {
          const v = (val as Record<string, unknown>)[f];
          if (typeof v === "string" && v.trim()) t[f] = v.trim();
        }
        if (Object.keys(t).length) texts[id] = t;
      }
    }
    return { order, hidden, texts };
  } catch {
    return EMPTY_LAYOUT;
  }
}

export interface ArrangedItem extends NavItem {
  hidden: boolean;
  locked: boolean;
}

/**
 * Saved order within each section; a built-in item missing from the saved order is slotted
 * after its nearest placed predecessor (in the built-in order).
 */
export function arrangeNav(layout: NavLayout): Record<NavGroupId, ArrangedItem[]> {
  const out = {} as Record<NavGroupId, ArrangedItem[]>;
  for (const g of NAV_GROUPS) {
    const builtIn = NAV_ITEMS.filter((i) => i.group === g.id);
    const saved = layout.order[g.id].filter((id) => builtIn.some((b) => b.id === id));
    const ids = [...saved];
    builtIn.forEach((item, idx) => {
      if (ids.includes(item.id)) return;
      let insertAt = 0;
      for (let p = idx - 1; p >= 0; p--) {
        const pos = ids.indexOf(builtIn[p]!.id);
        if (pos >= 0) {
          insertAt = pos + 1;
          break;
        }
      }
      ids.splice(insertAt, 0, item.id);
    });
    out[g.id] = ids.map((id) => {
      const base = builtIn.find((b) => b.id === id)!;
      const t = layout.texts[id] ?? {};
      return {
        ...base,
        label: t.label ?? base.label,
        title: t.title ?? base.title,
        description: t.description ?? base.description,
        tab: t.tab ?? base.tab,
        hidden: layout.hidden.includes(id) && !LOCKED_NAV.has(id),
        locked: LOCKED_NAV.has(id),
      };
    });
  }
  return out;
}

/** Rows for the layout editor: one per group with its arranged items. */
export function groupRows(layout: NavLayout): Array<{ group: NavGroup; items: ArrangedItem[] }> {
  const arranged = arrangeNav(layout);
  return NAV_GROUPS.map((group) => ({ group, items: arranged[group.id] }));
}

export function serializeNavLayout(layout: NavLayout): string {
  const texts: Record<string, FeatureTextOverride> = {};
  for (const [id, t] of Object.entries(layout.texts)) {
    const base = NAV_ITEMS.find((i) => i.id === id);
    if (!base) continue;
    const kept: FeatureTextOverride = {};
    for (const f of TEXT_FIELDS) {
      const v = t[f]?.trim();
      if (v && v !== base[f]) kept[f] = v;
    }
    if (Object.keys(kept).length) texts[id] = kept;
  }
  const isDefaultOrder = NAV_GROUPS.every((g) => {
    const builtIn = NAV_ITEMS.filter((i) => i.group === g.id).map((i) => i.id);
    const saved = layout.order[g.id];
    return saved.length === 0 || saved.join(",") === builtIn.join(",");
  });
  if (isDefaultOrder && !layout.hidden.length && !Object.keys(texts).length) return "";
  return JSON.stringify({ order: layout.order, hidden: layout.hidden, texts });
}

/** Built-in tab name → renamed tab name, for applyTitle. */
export function tabRenames(layout: NavLayout): Record<string, string> {
  const out: Record<string, string> = {};
  for (const item of NAV_ITEMS) {
    const t = layout.texts[item.id]?.tab;
    if (t && t !== item.tab) out[item.tab] = t;
  }
  return out;
}

export function navLabel(id: string, layout: NavLayout): string {
  const item = NAV_ITEMS.find((i) => i.id === id);
  return layout.texts[id]?.label ?? item?.label ?? id;
}

export function navItemFor(pathname: string): NavItem | null {
  let best: NavItem | null = null;
  for (const item of NAV_ITEMS) {
    const match =
      item.to === "/"
        ? pathname === "/"
        : pathname === item.to || pathname.startsWith(`${item.to}/`);
    if (match && (!best || item.to.length > best.to.length)) best = item;
  }
  return best;
}

export { Activity as RunsIcon, FileStack as DocumentsIcon };
