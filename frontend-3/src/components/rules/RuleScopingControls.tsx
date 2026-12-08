/**
 * The controls that say where a rule belongs and whom it applies to: a category picker (with
 * "new category" in place) and an "Apply to" picker that can point the rule at specific agents or
 * workflows.
 */
import { useState } from "react";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { RuleApplies, RuleCategory } from "@/types";
import { cn } from "@/lib/utils";

import { CategoryEditorDialog } from "./CategoryEditorDialog";
import { Pill, RuleIcon } from "./RulePills";
import { toneFor, useRuleCategories, useTargetOptions } from "./ruleScoping";

export function CategoryBadge({
  category,
}: {
  category: Pick<RuleCategory, "name" | "icon" | "color"> | null | undefined;
}) {
  if (!category) return null;
  return (
    <Pill tone={toneFor(category.color)}>
      <RuleIcon name={category.icon} className="h-3 w-3" /> {category.name}
    </Pill>
  );
}

export function CategoryPicker({
  value,
  onChange,
  scope,
}: {
  value: string | null;
  onChange: (id: string | null) => void;
  scope: "agent" | "workflow";
}) {
  const cats = useRuleCategories();
  const [creating, setCreating] = useState(false);
  const list = (cats.data ?? []).filter((c) =>
    c.builtin
      ? (c.scopes ?? [scope]).includes(scope)
      : !c.scope || c.scope === "both" || c.scope === scope,
  );
  return (
    <div className="flex flex-wrap gap-1.5">
      {list.map((c) => (
        <button
          key={c.id}
          type="button"
          onClick={() => onChange(value === c.id ? null : c.id)}
          className={cn(
            "rounded-full border px-0.5 py-0.5",
            value === c.id ? "border-primary" : "border-transparent opacity-70 hover:opacity-100",
          )}
        >
          <CategoryBadge category={c} />
        </button>
      ))}
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className="h-6 px-2 text-xs"
        onClick={() => setCreating(true)}
      >
        <Plus className="h-3 w-3" /> New category
      </Button>
      <CategoryEditorDialog
        open={creating}
        onOpenChange={setCreating}
        category={null}
        onSaved={(c) => onChange(c.id)}
      />
    </div>
  );
}

export function TargetPicker({
  scope,
  value,
  onChange,
}: {
  scope: "agent" | "workflow";
  value: string[];
  onChange: (v: string[]) => void;
}) {
  const options = useTargetOptions(scope);
  const [q, setQ] = useState("");
  const shown = (options.data ?? []).filter(
    (o) => !q || o.label.toLowerCase().includes(q.toLowerCase()),
  );
  const known = new Set((options.data ?? []).map((o) => o.id));
  return (
    <div className="space-y-2">
      <Input
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder={`Search ${scope}s`}
        className="h-8"
      />
      <div className="max-h-48 space-y-1 overflow-auto rounded-md border border-border p-2">
        {value
          .filter((v) => !known.has(v))
          .map((v) => (
            <label key={v} className="flex items-center gap-2 text-sm text-muted-foreground">
              <Checkbox checked onCheckedChange={() => onChange(value.filter((x) => x !== v))} />{" "}
              {v} (no longer exists)
            </label>
          ))}
        {shown.map((o) => (
          <label key={o.id} className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={value.includes(o.id)}
              onCheckedChange={(c) =>
                onChange(c ? [...value, o.id] : value.filter((x) => x !== o.id))
              }
            />
            {o.label}
          </label>
        ))}
        {!shown.length && <p className="text-xs text-muted-foreground">No {scope}s.</p>}
      </div>
    </div>
  );
}

const APPLIES: Array<{ value: RuleApplies; label: string; help: string }> = [
  { value: "always", label: "Always", help: "Every {scope}, without exception." },
  {
    value: "ai",
    label: "When chosen",
    help: "Picked by hand or suggested by the AI for a {scope} it fits.",
  },
  { value: "targeted", label: "Specific {scope}s", help: "Only the {scope}s you point it at." },
];

export function AppliesPicker({
  scope,
  applies,
  targets,
  onChange,
  alwaysOnly,
}: {
  scope: "agent" | "workflow";
  applies: RuleApplies;
  targets: string[];
  onChange: (applies: RuleApplies, targets: string[]) => void;
  alwaysOnly?: boolean | undefined;
}) {
  return (
    <div className="space-y-2">
      <div className="grid gap-2 sm:grid-cols-3">
        {APPLIES.map((a) => (
          <button
            key={a.value}
            type="button"
            disabled={alwaysOnly && a.value !== "always"}
            onClick={() => onChange(a.value, targets)}
            className={cn(
              "rounded-lg border p-2 text-left text-xs disabled:opacity-40",
              applies === a.value
                ? "border-primary bg-primary/10"
                : "border-border hover:border-primary/40",
            )}
          >
            <p className="text-sm font-medium">{a.label.replace("{scope}", scope)}</p>
            <p className="text-muted-foreground">{a.help.replace(/\{scope\}/g, scope)}</p>
          </button>
        ))}
      </div>
      {alwaysOnly && (
        <p className="text-[11px] text-muted-foreground">This rule only works when always on.</p>
      )}
      {applies === "targeted" && (
        <TargetPicker scope={scope} value={targets} onChange={(t) => onChange("targeted", t)} />
      )}
    </div>
  );
}
