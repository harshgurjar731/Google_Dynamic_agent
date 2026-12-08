/**
 * `/rules`: the rules, by scope (agent or workflow), grouped by category, with recent activity,
 * create, enable/disable, bulk delete and sort. Recommended rules can be switched off or edited but
 * not deleted, so they are not selectable. A rule whose category is not (yet) listed still shows.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Plus, Shield, Tags } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { rulesApi } from "@/api/rules";
import { ManageCategoriesDialog } from "@/components/rules/ManageCategoriesDialog";
import { RuleCard } from "@/components/rules/RuleCard";
import { RuleCreateDialog } from "@/components/rules/RuleCreateDialog";
import { OutcomePill } from "@/components/rules/RulePills";
import { CategoryBadge } from "@/components/rules/RuleScopingControls";
import { useRuleCategories } from "@/components/rules/ruleScoping";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import { applySort, standardSorts, useSortKey } from "@/lib/sorting";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { Rule } from "@/types";

export const Route = createFileRoute("/rules/")({
  head: () => ({ meta: [{ title: "Rules — Agentic AI Design Patterns" }] }),
  component: RulesPage,
});

type Scope = "agent" | "workflow";
const SORTS = standardSorts<Rule>(
  (r) => r.name,
  (r) => r.created_at,
);
const getId = (r: Rule) => r.id;
const getLabel = (r: Rule) => r.name;
const deletable = (r: Rule) => r.source !== "seed";

function Segmented<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T;
  options: Array<[T, string]>;
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex rounded-lg border border-border p-0.5 text-xs">
      {options.map(([v, label]) => (
        <button
          key={v}
          type="button"
          onClick={() => onChange(v)}
          className={cn(
            "rounded-md px-3 py-1",
            value === v
              ? "bg-muted text-foreground"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

function ScopeRules({ scope, sort }: { scope: Scope; sort: string }) {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canDelete = allowed("DELETE", "/api/rules/x");
  const q = useQuery({ queryKey: QK.rules({ scope }), queryFn: () => rulesApi.list(scope) });
  const cats = useRuleCategories();
  const rules = useMemo(() => applySort(q.data ?? [], SORTS, sort), [q.data, sort]);
  const selection = useBulkSelection(rules, getId, deletable, getLabel, canDelete);
  const bulk = useBulkDelete({
    noun: "rule",
    deleteOne: rulesApi.remove,
    invalidate: [["rules"]],
    selection,
  });
  const toggle = useMutation({
    mutationFn: ({ rule, enabled }: { rule: Rule; enabled: boolean }) =>
      rulesApi.update(rule.id, { enabled }),
    onSuccess: async (r) => {
      toast.success(`${r.name} ${r.enabled ? "enabled" : "disabled"}`);
      await qc.invalidateQueries({ queryKey: ["rules"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  // Group by category; categories the list does not know yet still get a group.
  const groups = useMemo(() => {
    const known = new Map((cats.data ?? []).map((c) => [c.id, c]));
    const byCat = new Map<string, Rule[]>();
    for (const r of rules) {
      const key = r.category ?? r.type_category ?? "uncategorised";
      byCat.set(key, [...(byCat.get(key) ?? []), r]);
    }
    return [...byCat.entries()]
      .map(([id, list]) => ({ id, category: known.get(id) ?? null, list }))
      .sort((a, b) => (a.category?.name ?? a.id).localeCompare(b.category?.name ?? b.id));
  }, [rules, cats.data]);

  if (q.isLoading) return <Skeleton className="h-64" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!rules.length)
    return (
      <EmptyState
        icon={<Shield />}
        title={`No ${scope} rules yet`}
        description="Create one, or restore the recommended rules."
      />
    );
  return (
    <div className="space-y-4">
      <BulkActionBar
        selection={selection}
        noun="rule"
        onDelete={bulk.run}
        deleting={bulk.running}
      />
      {groups.map((g) => (
        <section key={g.id} className="space-y-2">
          <h3 className="flex items-center gap-2 text-sm font-semibold">
            {g.category ? (
              <CategoryBadge category={g.category} />
            ) : (
              <span className="capitalize">{g.id.replace(/_/g, " ")}</span>
            )}
            <span className="text-xs font-normal text-muted-foreground">{g.list.length}</span>
          </h3>
          <div className="grid gap-2 md:grid-cols-2">
            {g.list.map((r) => (
              <SelectableItem key={r.id} selection={selection} id={r.id} item={r}>
                <RuleCard rule={r} onToggle={(rule, enabled) => toggle.mutate({ rule, enabled })} />
              </SelectableItem>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

function RuleActivity({ scope }: { scope: Scope }) {
  const q = useQuery({
    queryKey: QK.ruleEvents({ scope, limit: 25 }),
    queryFn: () => rulesApi.events({ scope, limit: 25 }),
    refetchInterval: 30_000,
  });
  return (
    <div className="rounded-xl border border-border bg-card/60 p-3">
      <p className="mb-2 text-sm font-semibold">Recent activity</p>
      {q.isLoading ? (
        <Skeleton className="h-32" />
      ) : !(q.data ?? []).length ? (
        <p className="text-xs text-muted-foreground">No rule has acted yet.</p>
      ) : (
        <ul className="space-y-2">
          {(q.data ?? []).map((ev) => (
            <li key={ev.id} className="space-y-0.5 text-xs">
              <div className="flex items-center gap-1.5">
                <OutcomePill outcome={ev.outcome} />
                <Link
                  to="/rules/$id"
                  params={{ id: ev.rule_id }}
                  className="truncate font-medium hover:text-primary"
                >
                  {ev.rule_name ?? ev.rule_id}
                </Link>
                <span className="ml-auto shrink-0 text-muted-foreground">
                  {formatRelative(ev.created_at)}
                </span>
              </div>
              {ev.message && <p className="line-clamp-2 text-muted-foreground">{ev.message}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RulesPage() {
  const allowed = useAllowed();
  const canCreate = allowed("POST", "/api/rules");
  const [scope, setScope] = useState<Scope>("agent");
  const [sort, setSort] = useSortKey("rules");
  const [creating, setCreating] = useState(false);
  const [managing, setManaging] = useState(false);
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Govern"
        title="Rules"
        description="What agents and workflows must, should or may not do. Rules run at fixed checkpoints and block, warn or fix what they catch."
        actions={
          canCreate && (
            <div className="flex gap-2">
              <Button variant="outline" onClick={() => setManaging(true)}>
                <Tags /> Categories
              </Button>
              <Button onClick={() => setCreating(true)}>
                <Plus /> New rule
              </Button>
            </div>
          )
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented
          value={scope}
          onChange={setScope}
          options={[
            ["agent", "Agent rules"],
            ["workflow", "Workflow rules"],
          ]}
        />
        <SortSelect options={SORTS} value={sort} onChange={setSort} />
      </div>
      <div className="grid gap-5 xl:grid-cols-[1fr_320px]">
        <ScopeRules key={scope} scope={scope} sort={sort} />
        <RuleActivity scope={scope} />
      </div>
      <RuleCreateDialog
        key={`${scope}:${creating}`}
        open={creating}
        onOpenChange={setCreating}
        scope={scope}
      />
      <ManageCategoriesDialog open={managing} onOpenChange={setManaging} />
    </div>
  );
}
