/**
 * The single editor for rule categories. A built-in category opens read-only. A custom one is
 * configured: look, agent or workflow scope, which rule types it offers in "New rule", and the
 * defaults for rules created from it.
 *
 * - Types are grouped the way the built-in categories file them.
 * - Default enforcements are limited to those every chosen type supports, since others would be
 *   silently ignored for some.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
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
import { Textarea } from "@/components/ui/textarea";
import type { RuleCategory, RuleScope } from "@/types";
import { cn } from "@/lib/utils";

import { CATEGORY_META, CATEGORY_ORDER, ENFORCEMENT_META, Pill, RuleIcon } from "./RulePills";
import { CATEGORY_COLORS, CATEGORY_ICON_CHOICES, toneFor } from "./ruleScoping";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <Label>{title}</Label>
      {children}
    </div>
  );
}

export function CategoryEditorDialog({
  open,
  onOpenChange,
  category,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  category: RuleCategory | null;
  onSaved?: ((c: RuleCategory) => void) | undefined;
}) {
  const qc = useQueryClient();
  const types = useQuery({
    queryKey: ["rules", "types"],
    queryFn: () => rulesApi.types(),
    enabled: open,
  });
  const readOnly = !!category?.builtin;
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [color, setColor] = useState("slate");
  const [icon, setIcon] = useState("Tag");
  const [scope, setScope] = useState<RuleScope>("both");
  const [ruleTypes, setRuleTypes] = useState<string[]>([]);
  const [enforcement, setEnforcement] = useState<string>("");
  const [applies, setApplies] = useState<string>("always");
  useEffect(() => {
    if (!open) return;
    setName(category?.name ?? "");
    setDescription(category?.description ?? "");
    setColor(category?.color ?? "slate");
    setIcon(category?.icon ?? "Tag");
    setScope(category?.scope ?? "both");
    setRuleTypes(category?.rule_types ?? []);
    setEnforcement(category?.default_enforcement ?? "");
    setApplies(category?.default_applies ?? "always");
  }, [open, category]);

  const grouped = useMemo(() => {
    const list = (types.data ?? []).filter((t) => scope === "both" || t.scope === scope);
    return CATEGORY_ORDER.map((c) => ({
      cat: c,
      items: list.filter((t) => t.category === c),
    })).filter((g) => g.items.length);
  }, [types.data, scope]);
  const enforcements = useMemo(() => {
    const chosen = (types.data ?? []).filter((t) => ruleTypes.includes(t.key));
    if (!chosen.length) return Object.keys(ENFORCEMENT_META);
    return Object.keys(ENFORCEMENT_META).filter((e) =>
      chosen.every((t) => t.enforcements.includes(e)),
    );
  }, [types.data, ruleTypes]);
  useEffect(() => {
    if (enforcement && !enforcements.includes(enforcement)) setEnforcement("");
  }, [enforcements, enforcement]);

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: name.trim(),
        description,
        color,
        icon,
        scope,
        rule_types: ruleTypes,
        default_enforcement: enforcement || null,
        default_applies: applies,
      };
      return category
        ? rulesApi.updateCategory(category.id, { ...body, default_enforcement: enforcement })
        : rulesApi.createCategory(body);
    },
    onSuccess: (c) => {
      toast.success(category ? "Category updated." : "Category created.");
      void qc.invalidateQueries({ queryKey: ["rules"] });
      onSaved?.(c);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-auto">
        <DialogHeader>
          <DialogTitle>
            {readOnly ? category?.name : category ? "Edit category" : "New category"}
          </DialogTitle>
          {readOnly && (
            <DialogDescription>A built-in category. It cannot be changed.</DialogDescription>
          )}
        </DialogHeader>
        <fieldset disabled={readOnly} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Section title="Name">
              <Input value={name} onChange={(e) => setName(e.target.value)} />
            </Section>
            <Section title="Applies to">
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                value={scope}
                onChange={(e) => setScope(e.target.value as RuleScope)}
              >
                <option value="both">Agents and workflows</option>
                <option value="agent">Agents</option>
                <option value="workflow">Workflows</option>
              </select>
            </Section>
          </div>
          <Section title="Description">
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </Section>
          <Section title="Look">
            <div className="flex flex-wrap items-center gap-1.5">
              {CATEGORY_COLORS.map((c) => (
                <button
                  key={c}
                  type="button"
                  onClick={() => setColor(c)}
                  className={cn(
                    "rounded-full border p-0.5",
                    color === c ? "border-foreground" : "border-transparent",
                  )}
                >
                  <Pill tone={toneFor(c)}>{c}</Pill>
                </button>
              ))}
            </div>
            <div className="flex flex-wrap gap-1">
              {CATEGORY_ICON_CHOICES.map((i) => (
                <button
                  key={i}
                  type="button"
                  aria-label={i}
                  onClick={() => setIcon(i)}
                  className={cn(
                    "rounded-md border p-1.5",
                    icon === i ? "border-primary text-primary" : "border-border",
                  )}
                >
                  <RuleIcon name={i} />
                </button>
              ))}
            </div>
          </Section>
          <Section title="Rule types offered in “New rule”">
            <div className="space-y-2">
              {grouped.map((g) => (
                <div key={g.cat}>
                  <p className="text-[11px] font-semibold text-muted-foreground uppercase">
                    {CATEGORY_META[g.cat]?.name ?? g.cat}
                  </p>
                  <div className="grid gap-1 sm:grid-cols-2">
                    {g.items.map((t) => (
                      <label key={t.key} className="flex items-center gap-2 text-sm">
                        <Checkbox
                          checked={ruleTypes.includes(t.key)}
                          onCheckedChange={(c) =>
                            setRuleTypes(
                              c ? [...ruleTypes, t.key] : ruleTypes.filter((x) => x !== t.key),
                            )
                          }
                        />
                        {t.name}{" "}
                        <span className="text-[10px] text-muted-foreground">{t.scope}</span>
                      </label>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </Section>
          <div className="grid gap-3 sm:grid-cols-2">
            <Section title="Default enforcement">
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                value={enforcement}
                onChange={(e) => setEnforcement(e.target.value)}
              >
                <option value="">The rule type’s own</option>
                {enforcements.map((e) => (
                  <option key={e} value={e}>
                    {ENFORCEMENT_META[e]?.label ?? e}
                  </option>
                ))}
              </select>
            </Section>
            <Section title="Default “applies”">
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                value={applies}
                onChange={(e) => setApplies(e.target.value)}
              >
                <option value="always">Always</option>
                <option value="ai">When chosen</option>
                <option value="targeted">Specific agents or workflows</option>
              </select>
            </Section>
          </div>
        </fieldset>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {readOnly ? "Close" : "Cancel"}
          </Button>
          {!readOnly && (
            <Button onClick={() => save.mutate()} disabled={!name.trim() || save.isPending}>
              {save.isPending && <Loader2 className="animate-spin" />} Save
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
