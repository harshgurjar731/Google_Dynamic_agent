/** A workflow's rules (and who put each there) and what they decided recently. */
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";

import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { CreatedAt } from "@/components/shared/CreatedAt";

import { EnforcementPill, OutcomePill, RuleIcon, SourcePill, renderSummary } from "./RulePills";

export function WorkflowRulesPanel({ name }: { name: string }) {
  const q = useQuery({
    queryKey: ["rules", "workflow", name],
    queryFn: () => rulesApi.workflowRules(name),
  });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (q.error) return <p className="text-sm text-red-400">{errorMessage(q.error)}</p>;
  const rules = q.data?.rules ?? [];
  const events = q.data?.events ?? [];
  return (
    <div className="space-y-4">
      {rules.length ? (
        <ul className="space-y-1.5">
          {rules.map((r) => (
            <li
              key={r.id}
              className="flex items-start gap-2 rounded-md border border-border px-3 py-2 text-sm"
            >
              <RuleIcon name={r.icon} className="mt-0.5 h-4 w-4 text-primary" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium">{r.name}</span>
                  <SourcePill source={r.applied_by} />
                  <EnforcementPill enforcement={r.enforcement} />
                </div>
                <p className="text-xs text-muted-foreground">{renderSummary(r)}</p>
                {r.reason && <p className="text-xs text-muted-foreground italic">{r.reason}</p>}
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">No rules apply to this workflow.</p>
      )}
      <div>
        <p className="mb-1 text-xs font-semibold text-muted-foreground uppercase">
          Recent decisions
        </p>
        {events.length ? (
          <ul className="space-y-1 text-xs">
            {events.slice(0, 30).map((e) => (
              <li key={String(e.id)} className="flex flex-wrap items-center gap-2">
                <OutcomePill outcome={e.outcome} />
                <span className="font-medium">{e.rule_name ?? e.rule_id}</span>
                {e.step_id && <span className="font-mono text-muted-foreground">{e.step_id}</span>}
                <span className="min-w-0 flex-1 truncate text-muted-foreground">{e.message}</span>
                <CreatedAt value={e.created_at} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-muted-foreground">
            Nothing decided yet (passes are not listed).
          </p>
        )}
      </div>
    </div>
  );
}
