/**
 * The parameters form for a rule type, rendered from its field definitions. Some choices come from
 * the live inventory (models, tools, connectors) rather than a fixed list.
 *
 * - Selected values stay visible even if they vanished from the inventory, so a deleted connector
 *   can still be removed from the rule.
 * - Pinned models show as chips, alongside any other model the account can call.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";

import { connectorsApi, toolsApi } from "@/api";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { useModelConfig } from "@/lib/models";
import type { RuleParamField } from "@/types";
import { cn } from "@/lib/utils";

type Option = { value: string; label: string };

function useOptions(fields: RuleParamField[]): Record<string, Option[]> {
  const needs = new Set(fields.map((f) => f.options_source).filter(Boolean));
  const tools = useQuery({
    queryKey: ["tools"],
    queryFn: toolsApi.list,
    enabled: needs.has("tools"),
    staleTime: 30_000,
  });
  const connectors = useQuery({
    queryKey: ["connectors"],
    queryFn: () => connectorsApi.list(),
    enabled: needs.has("connectors"),
    staleTime: 30_000,
  });
  const models = useModelConfig();
  const modelOptions = [
    ...models.choices.map((c) => ({ value: c.value, label: c.label })),
    ...models.allModels
      .filter((m) => !models.choices.some((c) => c.value === m.id))
      .map((m) => ({ value: m.id, label: m.id })),
  ];
  return {
    tools: (tools.data ?? []).map((t) => ({ value: t.name, label: t.name })),
    connectors: (connectors.data ?? []).map((c) => ({ value: c.id, label: c.name })),
    models: modelOptions,
  };
}

/** Options for a field: its own list or the inventory, plus any selected value that has since vanished. */
function optionsFor(
  field: RuleParamField,
  inventory: Record<string, Option[]>,
  value: unknown,
): Option[] {
  const base =
    field.options ?? (field.options_source ? (inventory[field.options_source] ?? []) : []);
  const selected = Array.isArray(value)
    ? value.map(String)
    : value != null && value !== ""
      ? [String(value)]
      : [];
  const missing = selected
    .filter((v) => !base.some((o) => o.value === v))
    .map((v) => ({ value: v, label: `${v} (no longer available)` }));
  return [...base, ...missing];
}

function ChoiceChips({
  options,
  value,
  onChange,
}: {
  options: Option[];
  value: string[];
  onChange: (v: string[]) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map((o) => {
        const on = value.includes(o.value);
        return (
          <button
            key={o.value}
            type="button"
            onClick={() => onChange(on ? value.filter((x) => x !== o.value) : [...value, o.value])}
            className={cn(
              "rounded-full border px-2.5 py-0.5 text-xs",
              on
                ? "border-primary/60 bg-primary/15 text-primary"
                : "border-border text-muted-foreground hover:text-foreground",
            )}
          >
            {o.label}
          </button>
        );
      })}
      {!options.length && (
        <span className="text-xs text-muted-foreground">Nothing to choose from yet.</span>
      )}
    </div>
  );
}

function TagInput({
  value,
  onChange,
  placeholder,
}: {
  value: string[];
  onChange: (v: string[]) => void;
  placeholder?: string | undefined;
}) {
  const [draft, setDraft] = useState("");
  const add = () => {
    const t = draft.trim();
    if (t && !value.includes(t)) onChange([...value, t]);
    setDraft("");
  };
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-1">
        {value.map((t) => (
          <span
            key={t}
            className="flex items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-xs"
          >
            {t}
            <button
              type="button"
              aria-label={`Remove ${t}`}
              onClick={() => onChange(value.filter((x) => x !== t))}
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
      </div>
      <Input
        value={draft}
        placeholder={placeholder ?? "Type and press Enter"}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            add();
          }
        }}
        onBlur={add}
        className="h-8"
      />
    </div>
  );
}

function FieldControl({
  field,
  value,
  onChange,
  inventory,
}: {
  field: RuleParamField;
  value: unknown;
  onChange: (v: unknown) => void;
  inventory: Record<string, Option[]>;
}) {
  const opts = optionsFor(field, inventory, value);
  switch (field.kind) {
    case "tags":
      return <TagInput value={Array.isArray(value) ? value.map(String) : []} onChange={onChange} />;
    case "multiselect":
      return (
        <ChoiceChips
          options={opts}
          value={Array.isArray(value) ? value.map(String) : []}
          onChange={onChange}
        />
      );
    case "checkboxes":
      return (
        <div className="grid gap-1.5 sm:grid-cols-2">
          {opts.map((o) => {
            const list = Array.isArray(value) ? value.map(String) : [];
            return (
              <label key={o.value} className="flex items-center gap-2 text-sm">
                <Checkbox
                  checked={list.includes(o.value)}
                  onCheckedChange={(c) =>
                    onChange(c ? [...list, o.value] : list.filter((x) => x !== o.value))
                  }
                />
                {o.label}
              </label>
            );
          })}
        </div>
      );
    case "select":
      return (
        <select
          className="h-8 w-full rounded-md border border-input bg-background px-2 text-sm"
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
        >
          {opts.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      );
    case "number": {
      const n = Number(value ?? field.default ?? 0);
      if (field.min != null && field.max != null && field.max - field.min <= 100)
        return (
          <div className="flex items-center gap-3">
            <Slider
              value={[n]}
              min={field.min}
              max={field.max}
              step={field.max - field.min <= 1 ? 0.05 : 1}
              onValueChange={([v]) => onChange(v)}
              className="flex-1"
            />
            <span className="w-12 text-right text-sm tabular-nums">{n}</span>
          </div>
        );
      return (
        <Input
          type="number"
          value={Number.isFinite(n) ? n : ""}
          {...(field.min != null ? { min: field.min } : {})}
          {...(field.max != null ? { max: field.max } : {})}
          onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
          className="h-8 w-40"
        />
      );
    }
    case "toggle":
      return <Switch checked={!!value} onCheckedChange={onChange} />;
    default:
      return (
        <Input
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
          className="h-8"
        />
      );
  }
}

export function RuleParamsForm({
  fields,
  value,
  onChange,
}: {
  fields: RuleParamField[];
  value: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
}) {
  const inventory = useOptions(fields);
  if (!fields.length)
    return <p className="text-xs text-muted-foreground">This rule has nothing to configure.</p>;
  return (
    <div className="space-y-4">
      {fields.map((f) => (
        <div key={f.key} className="space-y-1.5">
          <Label>{f.label}</Label>
          <FieldControl
            field={f}
            value={value[f.key] ?? f.default}
            onChange={(v) => onChange({ ...value, [f.key]: v })}
            inventory={inventory}
          />
          {f.help && <p className="text-[11px] text-muted-foreground">{f.help}</p>}
        </div>
      ))}
    </div>
  );
}
