/** One rule on the Rules page: what it does, how strict it is, and whether it is on (with a switch). */
import { Link } from "@tanstack/react-router";

import { CreatedAt } from "@/components/shared/CreatedAt";
import { Switch } from "@/components/ui/switch";
import { useAllowed } from "@/lib/policy";
import type { Rule } from "@/types";

import { EnforcementPill, Pill, RuleIcon, SourcePill, renderSummary } from "./RulePills";
import { appliesOf } from "./ruleScoping";

const APPLIES_LABEL = { always: "Always on", targeted: "Targeted", ai: "Optional" } as const;

export function RuleCard({
  rule,
  onToggle,
  select,
}: {
  rule: Rule;
  onToggle?: ((rule: Rule, enabled: boolean) => void) | undefined;
  select?: React.ReactNode;
}) {
  const allowed = useAllowed();
  const canEdit = allowed("PATCH", `/api/rules/${rule.id}`);
  const applies = appliesOf(rule);
  return (
    <div className="flex flex-col gap-2 rounded-xl border border-border bg-card/60 p-4">
      <div className="flex items-start gap-2.5">
        {select}
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary">
          <RuleIcon name={rule.icon} />
        </span>
        <Link to="/rules/$id" params={{ id: rule.id }} className="min-w-0 flex-1 hover:underline">
          <p className="truncate font-medium">{rule.name}</p>
          <p className="line-clamp-2 text-xs text-muted-foreground">{renderSummary(rule)}</p>
        </Link>
        <Switch
          checked={rule.enabled}
          disabled={!canEdit || !onToggle}
          onCheckedChange={(v) => onToggle?.(rule, v)}
          aria-label={rule.enabled ? "Turn off" : "Turn on"}
        />
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <EnforcementPill enforcement={rule.enforcement} />
        <Pill tone={applies === "always" ? "violet" : applies === "targeted" ? "sky" : "slate"}>
          {APPLIES_LABEL[applies]}
          {applies === "targeted" ? ` (${rule.targets.length})` : ""}
        </Pill>
        <Pill tone="slate">{rule.scope}</Pill>
        {rule.source !== "user" && <SourcePill source={rule.source} />}
        {rule.usage && rule.usage.agents > 0 && (
          <span className="text-[11px] text-muted-foreground">on {rule.usage.agents} agents</span>
        )}
        <CreatedAt value={rule.created_at} className="ml-auto text-[11px] text-muted-foreground" />
      </div>
    </div>
  );
}
