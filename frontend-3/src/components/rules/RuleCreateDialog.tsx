/**
 * Creates a rule in two short steps: choose what it checks, then adjust it. Every choice starts on
 * the rule type's recommended default.
 *
 * - Every opening starts fresh, on the tab the user came from.
 * - A category's defaults apply where the rule type supports them.
 * - A rule that only works when always on starts that way.
 * - Custom categories offer their listed rule types exactly like built-in ones.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { RuleApplies, RuleType } from "@/types";
import { cn } from "@/lib/utils";

import { RuleParamsForm } from "./RuleParamsForm";
import { CATEGORY_META, CATEGORY_ORDER, ENFORCEMENT_META, RuleIcon } from "./RulePills";
import { AppliesPicker, CategoryPicker } from "./RuleScopingControls";
import { ALWAYS_ON_ONLY, appliesToFields, useRuleCategories } from "./ruleScoping";

export function RuleCreateDialog({
  open,
  onOpenChange,
  scope: initialScope = "agent",
  category: initialCategory = null,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  scope?: "agent" | "workflow";
  category?: string | null;
}) {
  const qc = useQueryClient();
  const types = useQuery({
    queryKey: ["rules", "types"],
    queryFn: () => rulesApi.types(),
    enabled: open,
  });
  const cats = useRuleCategories();
  const [scope, setScope] = useState<"agent" | "workflow">(initialScope);
  const [category, setCategory] = useState<string | null>(initialCategory);
  const [type, setType] = useState<RuleType | null>(null);
  const [name, setName] = useState("");
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [enforcement, setEnforcement] = useState("");
  const [applies, setApplies] = useState<RuleApplies>("ai");
  const [targets, setTargets] = useState<string[]>([]);

  // Every opening starts fresh, on the tab the user came from.
  useEffect(() => {
    if (!open) return;
    setScope(initialScope);
    setCategory(initialCategory);
    setType(null);
  }, [open, initialScope, initialCategory]);

  const cat = (cats.data ?? []).find((c) => c.id === category) ?? null;
  const offered = useMemo(() => {
    const list = (types.data ?? []).filter((t) => t.scope === scope);
    return cat ? list.filter((t) => cat.rule_types.includes(t.key)) : list;
  }, [types.data, scope, cat]);
  const grouped = CATEGORY_ORDER.map((c) => ({
    c,
    items: offered.filter((t) => t.category === c),
  })).filter((g) => g.items.length);
  const others = offered.filter((t) => !CATEGORY_ORDER.includes(t.category));

  const choose = (t: RuleType) => {
    setType(t);
    setName(t.name);
    setParams({ ...t.defaults });
    const catEnf = cat?.default_enforcement;
    setEnforcement(catEnf && t.enforcements.includes(catEnf) ? catEnf : t.default_enforcement);
    const catApplies = (cat?.default_applies as RuleApplies | undefined) ?? "ai";
    setApplies(ALWAYS_ON_ONLY.has(t.key) ? "always" : catApplies);
    setTargets([]);
    if (!category) setCategory(t.category);
  };

  const create = useMutation({
    mutationFn: () =>
      rulesApi.create({
        type: type!.key,
        name: name.trim(),
        params,
        enforcement,
        enabled: true,
        category,
        ...appliesToFields(applies, targets),
      }),
    onSuccess: (r) => {
      toast.success(`Rule “${r.name}” created`);
      void qc.invalidateQueries({ queryKey: ["rules"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-3xl overflow-auto">
        <DialogHeader>
          <DialogTitle>{type ? type.name : "New rule"}</DialogTitle>
          <DialogDescription>
            {type ? type.description : "Choose what the rule checks."}
          </DialogDescription>
        </DialogHeader>
        {!type ? (
          <div className="space-y-3">
            <Tabs value={scope} onValueChange={(v) => setScope(v as "agent" | "workflow")}>
              <TabsList>
                <TabsTrigger value="agent">Agent rules</TabsTrigger>
                <TabsTrigger value="workflow">Workflow rules</TabsTrigger>
              </TabsList>
            </Tabs>
            <CategoryPicker value={category} onChange={setCategory} scope={scope} />
            {types.isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
            {[...grouped, ...(others.length ? [{ c: "other", items: others }] : [])].map((g) => (
              <div key={g.c} className="space-y-1.5">
                <p className="text-[11px] font-semibold text-muted-foreground uppercase">
                  {CATEGORY_META[g.c]?.name ?? "Other"}
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  {g.items.map((t) => (
                    <button
                      key={t.key}
                      type="button"
                      onClick={() => choose(t)}
                      className="flex items-start gap-2 rounded-lg border border-border p-3 text-left hover:border-primary/50"
                    >
                      <RuleIcon name={t.icon} className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                      <span>
                        <span className="block text-sm font-medium">{t.name}</span>
                        <span className="block text-xs text-muted-foreground">{t.description}</span>
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            ))}
            {!types.isLoading && !offered.length && (
              <p className="text-sm text-muted-foreground">No rule types in this category.</p>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label>Name</Label>
              <Input value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <RuleParamsForm fields={type.params} value={params} onChange={setParams} />
            <div className="space-y-1.5">
              <Label>When it is broken</Label>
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
                    <p className="text-sm font-medium">{ENFORCEMENT_META[e]?.label ?? e}</p>
                    <p className="text-muted-foreground">
                      {type.enforcement_help[e] ?? ENFORCEMENT_META[e]?.help}
                    </p>
                  </button>
                ))}
              </div>
            </div>
            <div className="space-y-1.5">
              <Label>Apply to</Label>
              <AppliesPicker
                scope={scope}
                applies={applies}
                targets={targets}
                alwaysOnly={ALWAYS_ON_ONLY.has(type.key)}
                onChange={(a, t) => {
                  setApplies(a);
                  setTargets(t);
                }}
              />
            </div>
            <div className="space-y-1.5">
              <Label>Category</Label>
              <CategoryPicker value={category} onChange={setCategory} scope={scope} />
            </div>
          </div>
        )}
        <DialogFooter>
          {type && (
            <Button variant="ghost" className="mr-auto" onClick={() => setType(null)}>
              <ArrowLeft /> Back
            </Button>
          )}
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          {type && (
            <Button
              onClick={() => create.mutate()}
              disabled={
                !name.trim() || create.isPending || (applies === "targeted" && !targets.length)
              }
            >
              {create.isPending && <Loader2 className="animate-spin" />} Create rule
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
