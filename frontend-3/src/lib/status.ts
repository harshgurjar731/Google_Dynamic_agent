/** Shared status identities (label and colour classes) and time formatting. */
import {
  Bot,
  Code,
  Cpu,
  GitBranch,
  GitMerge,
  Layers,
  Plug,
  Repeat,
  Timer,
  UserCheck,
  Wrench,
  type LucideIcon,
} from "lucide-react";

export interface StatusIdentity {
  label: string;
  className: string;
  dot: string;
  pulse?: boolean;
}

const NEUTRAL: StatusIdentity = {
  label: "Unknown",
  className: "bg-muted text-muted-foreground border-border",
  dot: "bg-muted-foreground",
};

export const EXECUTION_STATUS_IDENTITY: Record<string, StatusIdentity> = {
  PENDING: {
    label: "Pending",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
  },
  RUNNING: {
    label: "Running",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    dot: "bg-blue-400",
    pulse: true,
  },
  RETRYING_AFTER_ERROR: {
    label: "Retrying",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
    pulse: true,
  },
  COMPLETED: {
    label: "Completed",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  FAILED: {
    label: "Failed",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  CANCELLED: {
    label: "Cancelled",
    className: "bg-zinc-500/15 text-zinc-300 border-zinc-500/30",
    dot: "bg-zinc-400",
  },
  TERMINATED: {
    label: "Terminated",
    className: "bg-orange-500/15 text-orange-300 border-orange-500/30",
    dot: "bg-orange-400",
  },
  TIMED_OUT: {
    label: "Timed out",
    className: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    dot: "bg-rose-400",
  },
  CONTINUED_AS_NEW: {
    label: "Continued as new",
    className: "bg-violet-500/15 text-violet-300 border-violet-500/30",
    dot: "bg-violet-400",
  },
};

export function executionStatusIdentity(status: string | null | undefined): StatusIdentity {
  const key = String(status ?? "")
    .toUpperCase()
    .replace(/^WORKFLOW_EXECUTION_STATUS_/, "");
  return (
    EXECUTION_STATUS_IDENTITY[key] ?? { ...NEUTRAL, label: status ? String(status) : NEUTRAL.label }
  );
}

export interface StepTypeIdentity {
  label: string;
  icon: LucideIcon;
  className: string;
  text: string;
}

export const STEP_TYPE_IDENTITY: Record<string, StepTypeIdentity> = {
  agent: {
    label: "Agent",
    icon: Cpu,
    className: "bg-purple-500/15 text-purple-300 border-purple-500/30",
    text: "text-purple-400",
  },
  tool: {
    label: "Activity",
    icon: Wrench,
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    text: "text-blue-400",
  },
  connector: {
    label: "Integration",
    icon: Plug,
    className: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    text: "text-cyan-400",
  },
  condition: {
    label: "Condition",
    icon: GitBranch,
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    text: "text-amber-400",
  },
  transform: {
    label: "Transform",
    icon: Code,
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    text: "text-emerald-400",
  },
  human_review: {
    label: "Human review",
    icon: UserCheck,
    className: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    text: "text-indigo-400",
  },
  loop: {
    label: "Loop",
    icon: Repeat,
    className: "bg-pink-500/15 text-pink-300 border-pink-500/30",
    text: "text-pink-400",
  },
  parallel: {
    label: "Parallel",
    icon: Layers,
    className: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    text: "text-sky-400",
  },
  merge: {
    label: "Merge",
    icon: GitMerge,
    className: "bg-teal-500/15 text-teal-300 border-teal-500/30",
    text: "text-teal-400",
  },
  wait: {
    label: "Wait",
    icon: Timer,
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    text: "text-slate-400",
  },
  subworkflow: {
    label: "Sub-workflow",
    icon: Bot,
    className: "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30",
    text: "text-fuchsia-400",
  },
};

export function stepTypeIdentity(type: string | null | undefined): StepTypeIdentity {
  return (
    STEP_TYPE_IDENTITY[String(type ?? "")] ?? {
      label: String(type || "Step"),
      icon: Code,
      className: NEUTRAL.className,
      text: "text-muted-foreground",
    }
  );
}

export const TIER_IDENTITY: Record<string, StatusIdentity> = {
  domain: {
    label: "Domain",
    className: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    dot: "bg-indigo-400",
  },
  capability: {
    label: "Capability",
    className: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    dot: "bg-cyan-400",
  },
  process: {
    label: "Process",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  task: {
    label: "Task",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
  },
  concept: {
    label: "Concept",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
  },
};

export function tierIdentity(tier: string | null | undefined): StatusIdentity {
  return (
    TIER_IDENTITY[String(tier ?? "").toLowerCase()] ?? {
      ...NEUTRAL,
      label: tier ? String(tier) : "Concept",
    }
  );
}

export type ToolSource = "native" | "builtin" | "dynamic";

export const TOOL_SOURCE_IDENTITY: Record<ToolSource, StatusIdentity> = {
  native: {
    label: "Native",
    className: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    dot: "bg-sky-400",
  },
  builtin: {
    label: "Built-in",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
  },
  dynamic: {
    label: "Generated",
    className: "bg-violet-500/15 text-violet-300 border-violet-500/30",
    dot: "bg-violet-400",
  },
};

/** Must match the Tool Service's PREDEFINED_TOOL_NAMES. */
export const PROTECTED_TOOL_NAMES = [
  "get_weather",
  "calculate",
  "search_knowledge",
  "create_document",
  "send_email",
];

export function toolSource(id: string | number | null | undefined): ToolSource {
  const s = String(id ?? "");
  if (s.startsWith("native-")) return "native";
  if (s.startsWith("builtin-")) return "builtin";
  return "dynamic";
}

export function isEditableTool(id: string | number | null | undefined): boolean {
  return toolSource(id) === "dynamic";
}

export function isDeletableTool(
  id: string | number | null | undefined,
  name?: string | null,
): boolean {
  return toolSource(id) === "dynamic" && !PROTECTED_TOOL_NAMES.includes(String(name ?? ""));
}

export const DOCUMENT_STATUS_IDENTITY: Record<string, StatusIdentity> = {
  draft: {
    label: "Draft",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
  },
  pending: {
    label: "Pending",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
  },
  processing: {
    label: "Processing",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    dot: "bg-blue-400",
    pulse: true,
  },
  indexed: {
    label: "Indexed",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  published: {
    label: "Published",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  approved: {
    label: "Approved",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  failed: {
    label: "Failed",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  error: {
    label: "Error",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  archived: {
    label: "Archived",
    className: "bg-zinc-500/15 text-zinc-300 border-zinc-500/30",
    dot: "bg-zinc-400",
  },
};

export const TIMELINE_STATUS_IDENTITY: Record<string, StatusIdentity> = {
  current: {
    label: "Current",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  superseded: {
    label: "Superseded",
    className: "bg-zinc-500/15 text-zinc-300 border-zinc-500/30",
    dot: "bg-zinc-400",
  },
  upcoming: {
    label: "Upcoming",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    dot: "bg-blue-400",
  },
  expired: {
    label: "Expired",
    className: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    dot: "bg-rose-400",
  },
};

export const LIVE_STATE_IDENTITY: Record<string, StatusIdentity> = {
  connecting: {
    label: "Connecting",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
    pulse: true,
  },
  live: {
    label: "Live",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
    pulse: true,
  },
  reconnecting: {
    label: "Reconnecting",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
    pulse: true,
  },
  closed: {
    label: "Closed",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
  },
  disconnected: {
    label: "Disconnected",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  done: {
    label: "Done",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
  },
  error: {
    label: "Disconnected",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  idle: { label: "Idle", className: NEUTRAL.className, dot: NEUTRAL.dot },
};

export function statusFrom(
  table: Record<string, StatusIdentity>,
  key: string | null | undefined,
): StatusIdentity {
  return (
    table[String(key ?? "").toLowerCase()] ?? {
      ...NEUTRAL,
      label: key ? String(key) : NEUTRAL.label,
    }
  );
}

// ── time ──────────────────────────────────────────────────────────────

/** The backend sends naive UTC timestamps; a date-time without a zone is read as UTC. NaN when unparseable. */
export function parseServerTime(value: string | number | Date | null | undefined): number {
  if (value === null || value === undefined || value === "") return NaN;
  if (value instanceof Date) return value.getTime();
  if (typeof value === "number") return value < 1e12 ? value * 1000 : value;
  let s = String(value).trim();
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(s) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(s)) {
    s = `${s.replace(" ", "T")}Z`;
  }
  const t = Date.parse(s);
  return Number.isNaN(t) ? NaN : t;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const s = ms / 1000;
  if (s < 60) return `${s < 10 ? s.toFixed(1) : Math.round(s)}s`;
  const m = Math.floor(s / 60);
  const rs = Math.round(s % 60);
  if (m < 60) return rs ? `${m}m ${rs}s` : `${m}m`;
  const h = Math.floor(m / 60);
  const rm = m % 60;
  return rm ? `${h}h ${rm}m` : `${h}h`;
}

export function formatRelative(
  value: string | number | Date | null | undefined,
  now = Date.now(),
): string {
  const t = parseServerTime(value);
  if (Number.isNaN(t)) return "—";
  const diff = Math.round((now - t) / 1000);
  const future = diff < 0;
  const d = Math.abs(diff);
  let text: string;
  if (d < 10) return "just now";
  if (d < 60) text = `${d}s`;
  else if (d < 3600) text = `${Math.floor(d / 60)}m`;
  else if (d < 86400) text = `${Math.floor(d / 3600)}h`;
  else if (d < 86400 * 30) text = `${Math.floor(d / 86400)}d`;
  else return formatTimestamp(value);
  return future ? `in ${text}` : `${text} ago`;
}

export function formatTimestamp(value: string | number | Date | null | undefined): string {
  const t = parseServerTime(value);
  if (Number.isNaN(t)) return "—";
  return new Date(t).toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** "Created 5m ago" style for cards; falls back to the absolute date after 30 days. */
export function formatCreated(value: string | number | Date | null | undefined): string {
  const t = parseServerTime(value);
  if (Number.isNaN(t)) return "";
  return formatRelative(t);
}
