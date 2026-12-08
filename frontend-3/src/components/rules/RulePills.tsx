/** Pills and metadata for rules, used across the rules UI, the logs and the decision cards. */
import type { ReactNode } from "react";
import * as Icons from "lucide-react";
import type { LucideIcon } from "lucide-react";

import type { Rule, RuleType } from "@/types";
import { cn } from "@/lib/utils";

export type Tone = "green" | "blue" | "amber" | "red" | "slate" | "violet" | "sky";

const TONE_CLASS: Record<Tone, string> = {
  green: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  blue: "bg-blue-500/15 text-blue-300 border-blue-500/30",
  sky: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  amber: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  red: "bg-red-500/15 text-red-300 border-red-500/30",
  slate: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  violet: "bg-violet-500/15 text-violet-300 border-violet-500/30",
};

export function Pill({
  tone,
  children,
  className,
  title,
}: {
  tone: Tone;
  children: ReactNode;
  className?: string | undefined;
  title?: string | undefined;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-px text-[10px] font-medium whitespace-nowrap",
        TONE_CLASS[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export const OUTCOME_META: Record<string, { label: string; tone: Tone }> = {
  passed: { label: "Passed", tone: "green" },
  applied: { label: "Applied", tone: "sky" },
  fixed: { label: "Fixed", tone: "blue" },
  warned: { label: "Warned", tone: "amber" },
  blocked: { label: "Blocked", tone: "red" },
};

export function OutcomePill({ outcome }: { outcome: string }) {
  const m = OUTCOME_META[outcome] ?? { label: outcome, tone: "slate" as Tone };
  return <Pill tone={m.tone}>{m.label}</Pill>;
}

export const ENFORCEMENT_META: Record<string, { label: string; tone: Tone; help: string }> = {
  block: { label: "Block", tone: "red", help: "Stops the action and says why." },
  warn: { label: "Warn", tone: "amber", help: "Lets it through and records a warning." },
  fix: { label: "Fix automatically", tone: "blue", help: "Changes what it can so the rule holds." },
};

export function EnforcementPill({ enforcement }: { enforcement: string | null | undefined }) {
  const m = ENFORCEMENT_META[enforcement ?? ""] ?? {
    label: enforcement ?? "—",
    tone: "slate" as Tone,
  };
  return <Pill tone={m.tone}>{m.label}</Pill>;
}

export const SOURCE_META: Record<string, { label: string; tone: Tone }> = {
  always: { label: "Always on", tone: "violet" },
  targeted: { label: "Targeted", tone: "sky" },
  user: { label: "Added by you", tone: "slate" },
  ai: { label: "Suggested by AI", tone: "green" },
  seed: { label: "Recommended", tone: "violet" },
};

export function SourcePill({
  source,
  title,
}: {
  source: string | null | undefined;
  title?: string | undefined;
}) {
  const m = SOURCE_META[source ?? ""] ?? { label: source ?? "—", tone: "slate" as Tone };
  return (
    <Pill tone={m.tone} title={title}>
      {m.label}
    </Pill>
  );
}

/** Built-in categories (app/rules/catalog.py BUILTIN_CATEGORIES). */
export const CATEGORY_META: Record<string, { name: string; icon: string; color: Tone }> = {
  safety: { name: "Safety", icon: "ShieldAlert", color: "red" },
  data: { name: "Data protection", icon: "Lock", color: "amber" },
  tools: { name: "Tools and connectors", icon: "Wrench", color: "blue" },
  quality: { name: "Quality", icon: "BadgeCheck", color: "green" },
  limits: { name: "Limits", icon: "Gauge", color: "violet" },
};

export const CATEGORY_ORDER = Object.keys(CATEGORY_META);

/** A lucide icon by name (built-in category icons and the selectable ones), else a tag. */
export function RuleIcon({
  name,
  className,
}: {
  name: string | null | undefined;
  className?: string | undefined;
}) {
  const Icon = ((Icons as unknown as Record<string, LucideIcon>)[name ?? ""] ??
    Icons.Tag) as LucideIcon;
  return <Icon className={className ?? "h-4 w-4"} />;
}

/** The one-line summary of a rule (the server renders it; falls back to the type's summary). */
export function renderSummary(
  rule: Pick<Rule, "summary" | "description">,
  type?: Pick<RuleType, "summary"> | null,
): string {
  return rule.summary || rule.description || type?.summary || "";
}
