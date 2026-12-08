/** Display metadata for the Logs pages: span kinds, verdicts and time ranges. */
import {
  Activity,
  Bot,
  Brain,
  Globe,
  Layers,
  Play,
  Scale,
  Sparkles,
  Workflow,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { cn } from "@/lib/utils";

export interface KindMeta {
  label: string;
  icon: LucideIcon;
  tone: string;
}

export const KIND_META: Record<string, KindMeta> = {
  workflow: {
    label: "Workflow",
    icon: Workflow,
    tone: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  },
  run: { label: "Run", icon: Play, tone: "bg-sky-500/15 text-sky-300 border-sky-500/30" },
  pipeline: {
    label: "Pipeline",
    icon: Layers,
    tone: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  },
  http: { label: "HTTP", icon: Globe, tone: "bg-slate-500/15 text-slate-300 border-slate-500/30" },
  llm: { label: "LLM", icon: Brain, tone: "bg-amber-500/15 text-amber-300 border-amber-500/30" },
  agent: {
    label: "Agent",
    icon: Bot,
    tone: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
  tool: { label: "Tool", icon: Wrench, tone: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30" },
  rule: { label: "Rule", icon: Scale, tone: "bg-pink-500/15 text-pink-300 border-pink-500/30" },
  step: { label: "Step", icon: Sparkles, tone: "bg-teal-500/15 text-teal-300 border-teal-500/30" },
  span: { label: "Span", icon: Activity, tone: "bg-muted text-muted-foreground border-border" },
  other: { label: "Other", icon: Activity, tone: "bg-muted text-muted-foreground border-border" },
};

export function kindMeta(kind: string | null | undefined): KindMeta {
  return KIND_META[kind ?? ""] ?? { ...KIND_META["span"]!, label: kind || "Span" };
}

/** The trace kinds the Logs filter offers (the backend's KIND_PREFIXES). */
export const TRACE_KINDS = ["workflow", "run", "pipeline", "http", "llm"] as const;

export function KindPill({
  kind,
  className,
}: {
  kind: string | null | undefined;
  className?: string | undefined;
}) {
  const m = kindMeta(kind);
  const Icon = m.icon;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-px text-[10px] font-medium",
        m.tone,
        className,
      )}
    >
      <Icon className="h-3 w-3" /> {m.label}
    </span>
  );
}

export type Verdict = "pass" | "fixed" | "warn" | "fail";

export const VERDICT_META: Record<Verdict, { label: string; tone: string }> = {
  pass: { label: "Pass", tone: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
  fixed: { label: "Fixed", tone: "bg-sky-500/15 text-sky-300 border-sky-500/30" },
  warn: { label: "Warn", tone: "bg-amber-500/15 text-amber-300 border-amber-500/30" },
  fail: { label: "Fail", tone: "bg-red-500/15 text-red-300 border-red-500/30" },
};

/** Raw verdicts as recorded (tracing.RULE_VERDICT) mapped to the four shown. */
const RAW: Record<string, Verdict> = {
  passed: "pass",
  applied: "pass",
  fixed: "fixed",
  warned: "warn",
  blocked: "fail",
};

export function normaliseVerdict(v: string | null | undefined): Verdict | null {
  const s = String(v ?? "");
  if (s in VERDICT_META) return s as Verdict;
  return RAW[s] ?? null;
}

export function VerdictPill({ verdict }: { verdict: string | null | undefined }) {
  const v = normaliseVerdict(verdict);
  if (!v)
    return (
      <span className="rounded-full border border-border px-2 py-px text-[10px]">
        {verdict || "—"}
      </span>
    );
  return (
    <span
      className={cn("rounded-full border px-2 py-px text-[10px] font-medium", VERDICT_META[v].tone)}
    >
      {VERDICT_META[v].label}
    </span>
  );
}

export function isErrorSpan(span: {
  status?: string | null | undefined;
  attributes?: Record<string, unknown> | undefined;
}): boolean {
  const s = String(span.status ?? "").toUpperCase();
  return s === "ERROR" || s === "STATUS_CODE_ERROR" || !!span.attributes?.["error.type"];
}

/** Pretty-prints JSON strings and objects; other values as text. */
export function pretty(value: unknown): string {
  if (typeof value === "string") {
    const t = value.trim();
    if ((t.startsWith("{") && t.endsWith("}")) || (t.startsWith("[") && t.endsWith("]"))) {
      try {
        return JSON.stringify(JSON.parse(t), null, 2);
      } catch {
        return value;
      }
    }
    return value;
  }
  if (value === null || value === undefined) return "";
  return typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
}

export function formatTokens(n: unknown): string {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "—";
  return v >= 1000 ? `${(v / 1000).toFixed(v >= 10_000 ? 0 : 1)}k` : String(v);
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`;
}

export function nsToDate(ns: number | null | undefined): Date | null {
  return ns ? new Date(Math.floor(ns / 1_000_000)) : null;
}

export const TIME_RANGES: Array<{ hours: number; label: string }> = [
  { hours: 1, label: "Last hour" },
  { hours: 6, label: "Last 6 hours" },
  { hours: 24, label: "Last 24 hours" },
  { hours: 72, label: "Last 3 days" },
  { hours: 168, label: "Last 7 days" },
  { hours: 720, label: "Last 30 days" },
];
