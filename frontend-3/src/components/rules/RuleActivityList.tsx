/** Every rule on one agent, with what it has decided: the agent's rule output. */
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";

import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { CreatedAt } from "@/components/shared/CreatedAt";

import { OUTCOME_META, OutcomePill } from "./RulePills";

export function RuleActivityList({ agentId }: { agentId: string }) {
  const q = useQuery({
    queryKey: ["rules", "activity", agentId],
    queryFn: () => rulesApi.agentActivity(agentId),
  });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (q.error) return <p className="text-sm text-red-400">{errorMessage(q.error)}</p>;
  const rows = q.data?.activity.rules ?? [];
  const blocks = q.data?.recent_blocks ?? [];
  return (
    <div className="space-y-3">
      {rows.length ? (
        <ul className="divide-y divide-border rounded-lg border border-border">
          {rows.map((r) => (
            <li key={r.rule_id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
              <span className="font-medium">{r.rule_name ?? r.rule_id}</span>
              <span className="flex flex-wrap gap-1">
                {Object.entries(r.counts).map(([k, v]) => (
                  <span key={k} className="text-[11px] text-muted-foreground">
                    {v} {(OUTCOME_META[k]?.label ?? k).toLowerCase()}
                  </span>
                ))}
              </span>
              <span className="ml-auto flex items-center gap-2">
                <OutcomePill outcome={r.last.outcome} />
                <CreatedAt
                  value={r.last.created_at}
                  className="text-[11px] text-muted-foreground"
                />
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">
          No rule has decided anything for this agent yet.
        </p>
      )}
      {blocks.length > 0 && (
        <div>
          <p className="mb-1 text-xs font-semibold text-muted-foreground uppercase">
            Recent blocks
          </p>
          <ul className="space-y-1 text-xs">
            {blocks.slice(0, 10).map((e) => (
              <li key={String(e.id)} className="flex gap-2">
                <OutcomePill outcome={e.outcome} />
                <span className="font-medium">{e.rule_name}</span>
                <span className="min-w-0 flex-1 truncate text-muted-foreground">{e.message}</span>
                <CreatedAt value={e.created_at} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
