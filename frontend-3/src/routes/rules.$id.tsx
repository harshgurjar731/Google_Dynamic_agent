/**
 * `/rules/$id`: one rule — parameters, enforcement, scoping (always on, targeted, or chosen per
 * agent/workflow), enable/disable, restore to the recommended settings, delete, and its recent
 * events. There is no single-rule GET: the rule is found in the list. The form re-seeds whenever
 * the saved rule changes underneath it. Recommended (seeded) rules can be restored, not deleted.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, Power, RotateCcw, Save, Shield, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { rulesApi } from "@/api/rules";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { RuleParamsForm } from "@/components/rules/RuleParamsForm";
import {
  ENFORCEMENT_META,
  EnforcementPill,
  OutcomePill,
  RuleIcon,
  SourcePill,
} from "@/components/rules/RulePills";
import { AppliesPicker, CategoryPicker } from "@/components/rules/RuleScopingControls";
import { ALWAYS_ON_ONLY, appliesOf, appliesToFields } from "@/components/rules/ruleScoping";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useAllowed } from "@/lib/policy";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { Rule, RuleApplies, RuleType } from "@/types";

export const Route = createFileRoute("/rules/$id")({
  head: () => ({ meta: [{ title: "Rule Detail — Agentic AI Design Patterns" }] }),
  component: RuleDetailPage,
});

function RuleEvents({ ruleId }: { ruleId: string }) {
  const q = useQuery({
    queryKey: QK.ruleEvents({ rule_id: ruleId }),
    queryFn: () => rulesApi.events({ rule_id: ruleId, include_passed: true, limit: 50 }),
  });
  return (
    <SectionCard title="Recent events">
      {q.isLoading ? (
        <Skeleton className="h-24" />
      ) : !(q.data ?? []).length ? (
        <p className="text-sm text-muted-foreground">This rule has not run yet.</p>
      ) : (
        <ul className="divide-y divide-border">
          {(q.data ?? []).map((ev) => (
            <li key={ev.id} className="flex flex-wrap items-center gap-2 py-1.5 text-sm">
              <OutcomePill outcome={ev.outcome} />
              <span className="text-xs text-muted-foreground">
                {ev.scope} {ev.subject_id}
                {ev.checkpoint ? ` · ${ev.checkpoint}` : ""}
              </span>
              {ev.message && (
                <span className="w-full truncate text-xs sm:w-auto sm:flex-1">{ev.message}</span>
              )}
              <span className="ml-auto text-xs text-muted-foreground">
                {formatRelative(ev.created_at)}
              </span>
              {ev.execution_id && (
                <Link
                  to="/logs/execution/$executionId"
                  params={{ executionId: ev.execution_id }}
                  className="text-xs text-primary hover:underline"
                >
                  Trace
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
    </SectionCard>
  );
}

function RuleDetail({ rule, type }: { rule: Rule; type: RuleType | undefined }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const canEdit = allowed("PATCH", `/api/rules/${rule.id}`);
  const canDelete = allowed("DELETE", `/api/rules/${rule.id}`) && rule.source !== "seed";
  const [name, setName] = useState(rule.name);
  const [description, setDescription] = useState(rule.description);
  const [params, setParams] = useState<Record<string, unknown>>(rule.params);
  const [enforcement, setEnforcement] = useState<string>(rule.enforcement);
  const [category, setCategory] = useState<string | null>(rule.category);
  const [applies, setApplies] = useState<RuleApplies>(appliesOf(rule));
  const [targets, setTargets] = useState<string[]>(rule.targets);
  // Re-seed whenever the saved rule changes underneath the form.
  useEffect(() => {
    setName(rule.name);
    setDescription(rule.description);
    setParams(rule.params);
    setEnforcement(rule.enforcement);
    setCategory(rule.category);
    setApplies(appliesOf(rule));
    setTargets(rule.targets);
  }, [rule]);
  const refresh = () => qc.invalidateQueries({ queryKey: ["rules"] });
  const dirty =
    name !== rule.name ||
    description !== rule.description ||
    JSON.stringify(params) !== JSON.stringify(rule.params) ||
    enforcement !== rule.enforcement ||
    category !== rule.category ||
    applies !== appliesOf(rule) ||
    JSON.stringify(targets) !== JSON.stringify(rule.targets);

  const save = useMutation({
    mutationFn: () =>
      rulesApi.update(rule.id, {
        name,
        description,
        params,
        enforcement,
        category,
        ...appliesToFields(applies, targets),
      }),
    onSuccess: async () => {
      toast.success("Rule saved");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const toggle = useMutation({
    mutationFn: () => rulesApi.update(rule.id, { enabled: !rule.enabled }),
    onSuccess: async (r) => {
      toast.success(`${r.name} ${r.enabled ? "enabled" : "disabled"}`);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const restore = useMutation({
    mutationFn: () => rulesApi.restore(rule.id),
    onSuccess: async () => {
      toast.success("Restored to the recommended settings");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => rulesApi.remove(rule.id),
    onSuccess: async () => {
      toast.success("Rule deleted");
      await refresh();
      void navigate({ to: "/rules" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-5">
      <Link
        to="/rules"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Rules
      </Link>
      <div className="flex flex-wrap items-start gap-3">
        <span className="rounded-lg bg-muted p-2.5 text-primary">
          <RuleIcon name={rule.icon} className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <h1
            className={cn(
              "text-xl font-semibold",
              !rule.enabled && "text-muted-foreground line-through",
            )}
          >
            {rule.name}
          </h1>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
            <span>{type?.name ?? rule.type}</span>·<span>{rule.scope} rule</span>
            <EnforcementPill enforcement={rule.enforcement} />
            <SourcePill source={rule.source} />
            {!!rule.usage?.agents && <span>used by {rule.usage.agents} agent(s)</span>}
          </div>
          {rule.summary && <p className="mt-1 text-sm text-muted-foreground">{rule.summary}</p>}
        </div>
        {canEdit && (
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={toggle.isPending}
              onClick={() => toggle.mutate()}
            >
              <Power /> {rule.enabled ? "Disable" : "Enable"}
            </Button>
            {rule.source === "seed" && (
              <Button
                variant="outline"
                size="sm"
                disabled={restore.isPending}
                onClick={() => restore.mutate()}
              >
                <RotateCcw /> Restore
              </Button>
            )}
            {canDelete && (
              <Button
                variant="outline"
                size="sm"
                className="text-red-400"
                disabled={remove.isPending}
                onClick={() => {
                  if (
                    window.confirm(
                      `Delete the rule “${rule.name}”? Agents and workflows that chose it stop applying it.`,
                    )
                  )
                    remove.mutate();
                }}
              >
                <Trash2 /> Delete
              </Button>
            )}
          </div>
        )}
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <SectionCard
          title="Settings"
          actions={
            canEdit && (
              <Button
                size="sm"
                disabled={!dirty || save.isPending || (applies === "targeted" && !targets.length)}
                onClick={() => save.mutate()}
              >
                <Save /> Save
              </Button>
            )
          }
        >
          <fieldset disabled={!canEdit} className="space-y-4">
            <div className="space-y-1">
              <Label className="text-xs">Name</Label>
              <Input value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">Description</Label>
              <Textarea
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>
            {type && type.params.length > 0 && (
              <div className="space-y-1">
                <Label className="text-xs">Parameters</Label>
                <RuleParamsForm fields={type.params} value={params} onChange={setParams} />
              </div>
            )}
            {type && (
              <div className="space-y-1">
                <Label className="text-xs">When it catches something</Label>
                <div className="grid gap-2 sm:grid-cols-3">
                  {type.enforcements.map((e) => (
                    <button
                      key={e}
                      type="button"
                      onClick={() => setEnforcement(e)}
                      className={cn(
                        "rounded-lg border p-2 text-left text-xs",
                        enforcement === e ? "border-primary bg-primary/10" : "border-border",
                      )}
                    >
                      <p className="font-medium">{ENFORCEMENT_META[e]?.label ?? e}</p>
                      <p className="text-muted-foreground">
                        {type.enforcement_help[e] ?? ENFORCEMENT_META[e]?.help}
                      </p>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </fieldset>
        </SectionCard>
        <SectionCard title="Scope">
          <fieldset disabled={!canEdit} className="space-y-4">
            <div className="space-y-1">
              <Label className="text-xs">Category</Label>
              <CategoryPicker value={category} onChange={setCategory} scope={rule.scope} />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">Applies</Label>
              <AppliesPicker
                scope={rule.scope}
                applies={applies}
                targets={targets}
                alwaysOnly={ALWAYS_ON_ONLY.has(rule.type)}
                onChange={(a, t) => {
                  setApplies(a);
                  setTargets(t);
                }}
              />
            </div>
            {type?.checkpoint_labels.length ? (
              <p className="text-xs text-muted-foreground">
                Runs at: {type.checkpoint_labels.join(", ")}
              </p>
            ) : null}
          </fieldset>
        </SectionCard>
      </div>
      <RuleEvents ruleId={rule.id} />
    </div>
  );
}

function RuleDetailPage() {
  const { id } = Route.useParams();
  const rules = useQuery({ queryKey: QK.rules({}), queryFn: () => rulesApi.list() });
  const types = useQuery({
    queryKey: QK.ruleTypes(),
    queryFn: () => rulesApi.types(),
    staleTime: 300_000,
  });
  const rule = useMemo(() => rules.data?.find((r) => r.id === id), [rules.data, id]);
  usePageCrumbs(rule ? [{ label: "Rules", to: "/rules" }, { label: rule.name }] : null);

  if (rules.isLoading) return <Skeleton className="h-96" />;
  if (rules.error) return <ErrorState error={rules.error} onRetry={() => void rules.refetch()} />;
  if (!rule)
    return (
      <EmptyState
        icon={<Shield />}
        title="Rule not found"
        action={
          <Button asChild variant="outline">
            <Link to="/rules">Back to rules</Link>
          </Button>
        }
      />
    );
  return <RuleDetail rule={rule} type={types.data?.find((t) => t.key === rule.type)} />;
}
