/**
 * Picks the optional rules for one agent or workflow. Always-on rules show locked; optional rules
 * can be added by hand or suggested by the AI, and each shows who added it and why.
 *
 * - Always-on rules are switched off on the Rules page, not per subject.
 * - Targeted rules apply only where a person pointed them, so they are not pickable here.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Lock, Plus, Sparkles, X } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { Button } from "@/components/ui/button";
import type { RuleRef, RuleSuggestion, RuleSuggestionResult } from "@/types";

import { EnforcementPill, RuleIcon, SourcePill } from "./RulePills";

export function RuleSelector({
  value,
  onChange,
  scope,
  suggest,
}: {
  value: RuleRef[];
  onChange: (refs: RuleRef[]) => void;
  scope: "agent" | "workflow";
  suggest?: (() => Promise<RuleSuggestionResult | RuleSuggestion[]>) | undefined;
}) {
  const rules = useQuery({
    queryKey: ["rules", "list", scope],
    queryFn: () => rulesApi.list(scope),
  });
  const [pick, setPick] = useState("");
  const [suggesting, setSuggesting] = useState(false);
  const all = (rules.data ?? []).filter((r) => r.enabled);
  const always = all.filter((r) => r.always_on);
  const optional = all.filter((r) => !r.always_on && !r.targets.length);
  const byId = new Map(all.map((r) => [r.id, r]));
  const chosen = new Set(value.map((v) => v.rule_id));
  const addable = optional.filter((r) => !chosen.has(r.id));

  const runSuggest = async () => {
    if (!suggest) return;
    setSuggesting(true);
    try {
      const r = await suggest();
      const list = Array.isArray(r) ? r : r.selected;
      const fresh = list.filter(
        (s) => !chosen.has(s.rule_id) && optional.some((o) => o.id === s.rule_id),
      );
      onChange([
        ...value,
        ...fresh.map((s) => ({ rule_id: s.rule_id, source: "ai" as const, reason: s.reason })),
      ]);
      toast.success(`Added ${fresh.length} suggested rule(s)`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setSuggesting(false);
    }
  };

  if (rules.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  return (
    <div className="space-y-2">
      {always.map((r) => (
        <div
          key={r.id}
          className="flex items-center gap-2 rounded-md border border-border bg-muted/20 px-2.5 py-1.5 text-sm"
        >
          <Lock className="h-3.5 w-3.5 text-muted-foreground" />
          <RuleIcon name={r.icon} className="h-3.5 w-3.5" />
          <span className="truncate">{r.name}</span>
          <SourcePill source="always" title="Always-on rules are switched off on the Rules page." />
          <EnforcementPill enforcement={r.enforcement} />
        </div>
      ))}
      {value.map((ref) => {
        const r = byId.get(ref.rule_id);
        return (
          <div
            key={ref.rule_id}
            className="flex items-start gap-2 rounded-md border border-border px-2.5 py-1.5 text-sm"
          >
            <RuleIcon name={r?.icon} className="mt-0.5 h-3.5 w-3.5" />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="truncate">{r?.name ?? ref.rule_id}</span>
                <SourcePill source={ref.source ?? "user"} />
                {r && <EnforcementPill enforcement={r.enforcement} />}
              </div>
              {ref.reason && <p className="text-xs text-muted-foreground">{ref.reason}</p>}
            </div>
            <button
              type="button"
              aria-label="Remove"
              onClick={() => onChange(value.filter((v) => v.rule_id !== ref.rule_id))}
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="h-8 min-w-48 flex-1 rounded-md border border-input bg-background px-2 text-sm"
          value={pick}
          onChange={(e) => setPick(e.target.value)}
          aria-label="Add a rule"
        >
          <option value="">Add an optional rule…</option>
          {addable.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!pick}
          onClick={() => {
            onChange([...value, { rule_id: pick, source: "user" }]);
            setPick("");
          }}
        >
          <Plus /> Add
        </Button>
        {suggest && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void runSuggest()}
            disabled={suggesting || !optional.length}
          >
            {suggesting ? <Loader2 className="animate-spin" /> : <Sparkles />} Suggest
          </Button>
        )}
      </div>
    </div>
  );
}
