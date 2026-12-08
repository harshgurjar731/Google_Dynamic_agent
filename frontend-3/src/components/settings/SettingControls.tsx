/**
 * The controls on the Settings page, one tile per setting, typed by the setting definition
 * (`/api/settings`: the backend's `app_settings` and the Tool Service's `runtime_settings`).
 */
import { useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Lock, RotateCcw, X } from "lucide-react";

import type { CatalogModel, ModelStatus, SettingItem } from "@/api/settings";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ACCENTS } from "@/lib/uiConfig";
import { cn } from "@/lib/utils";

import { NavLayoutEditor } from "./NavLayoutEditor";
import { displayValue, formatContext, sameValue, supports } from "./settingsModel";

export function SourceChip({
  source,
  overridden,
}: {
  source: string;
  overridden?: boolean | undefined;
}) {
  const meta: Record<string, [string, string]> = {
    override: ["Changed here", "border-primary/40 bg-primary/10 text-primary"],
    env: ["From the environment", "border-sky-500/30 bg-sky-500/10 text-sky-300"],
    default: ["Default", "border-border bg-muted text-muted-foreground"],
  };
  const [label, tone] = meta[overridden ? "override" : source] ?? meta["default"]!;
  return <span className={cn("rounded-full border px-1.5 py-0.5 text-[10px]", tone)}>{label}</span>;
}

const STATUS_TONE: Record<string, string> = {
  ok: "text-emerald-400",
  unchecked: "text-muted-foreground",
  unknown: "text-amber-300",
  deprecated: "text-amber-300",
  retired: "text-red-400",
  incapable: "text-red-400",
};

export function ModelStatusChip({ status }: { status: ModelStatus }) {
  if (status.status === "ok")
    return <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" aria-label="In the model list" />;
  const text =
    status.status === "unknown"
      ? "Not in the Vertex AI model list"
      : (status.message ?? status.status);
  return (
    <span
      className={cn("inline-flex items-center gap-1 text-[11px]", STATUS_TONE[status.status])}
      title={status.message}
    >
      <AlertTriangle className="h-3.5 w-3.5" /> {text}
    </span>
  );
}

export function ModelFacts({ model }: { model: CatalogModel | null | undefined }) {
  if (!model) return null;
  const caps = Object.entries(model.capabilities)
    .filter(([, v]) => v)
    .map(([k]) => k.replace(/_/g, " "));
  return (
    <p className="text-[11px] text-muted-foreground">
      {[
        formatContext(model.max_context_length),
        caps.slice(0, 5).join(", "),
        model.deprecation ? `retires ${model.deprecation.slice(0, 10)}` : "",
      ]
        .filter(Boolean)
        .join(" · ")}
    </p>
  );
}

/** The code model must not be used on code routes (and the like): the definition's prefixes. */
export const isExcludedModel = (name: string, item: Pick<SettingItem, "exclude_models">) =>
  !!name &&
  (item.exclude_models ?? []).some((p) => p && name.toLowerCase().startsWith(p.toLowerCase()));

export function ModelWarning({
  item,
  value,
  catalog,
}: {
  item: SettingItem;
  value: string;
  catalog: Map<string, CatalogModel>;
}) {
  if (!value || value.toLowerCase() === "none") return null;
  if (isExcludedModel(value, item))
    return (
      <p className="text-xs text-red-400">
        {item.exclude_reason || `'${value}' cannot be used here.`}
      </p>
    );
  if (!catalog.size) return null;
  const card = catalog.get(value);
  if (!card)
    return (
      <p className="text-xs text-amber-300">
        '{value}' is not in the Vertex AI model list for this project
      </p>
    );
  if (item.capability && !supports(card, item.capability))
    return (
      <p className="text-xs text-red-400">
        '{value}' does not support {item.capability}
      </p>
    );
  return <ModelFacts model={card} />;
}

function ModelInput({
  item,
  value,
  onChange,
  catalog,
}: {
  item: SettingItem;
  value: string;
  onChange: (v: string) => void;
  catalog: Map<string, CatalogModel>;
}) {
  const listId = `models-${item.target}-${item.key}`;
  const ids = [...new Set([...catalog.values()].map((m) => m.id))]
    .filter((id) => !isExcludedModel(id, item) && supports(catalog.get(id), item.capability))
    .sort();
  return (
    <div className="space-y-1">
      <Input
        list={listId}
        className="font-mono text-xs"
        value={value}
        placeholder={item.allow_none ? "none" : "gemini-…"}
        onChange={(e) => onChange(e.target.value.trim())}
      />
      <datalist id={listId}>
        {item.allow_none && <option value="none" />}
        {ids.map((id) => (
          <option key={id} value={id} />
        ))}
      </datalist>
      <ModelWarning item={item} value={value} catalog={catalog} />
    </div>
  );
}

export function ModelListInput({
  item,
  value,
  onChange,
  catalog,
}: {
  item: SettingItem;
  value: string[];
  onChange: (v: string[]) => void;
  catalog: Map<string, CatalogModel>;
}) {
  const [adding, setAdding] = useState("");
  const add = () => {
    const v = adding.trim();
    if (v && !value.includes(v)) onChange([...value, v]);
    setAdding("");
  };
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-1">
        {value.map((m) => (
          <span
            key={m}
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[11px]",
              catalog.size && !catalog.get(m)
                ? "border-amber-500/40 text-amber-300"
                : "border-border",
            )}
          >
            {m}
            <button
              type="button"
              aria-label={`Remove ${m}`}
              onClick={() => onChange(value.filter((x) => x !== m))}
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
      </div>
      <div className="flex gap-1.5">
        <ModelInput item={item} value={adding} onChange={setAdding} catalog={catalog} />
        <button
          type="button"
          className="rounded-md border border-border px-3 text-xs"
          onClick={add}
        >
          Add
        </button>
      </div>
    </div>
  );
}

export function SwatchPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {Object.entries(ACCENTS).map(([id, a]) => (
        <button
          key={id}
          type="button"
          title={a.label}
          onClick={() => onChange(id)}
          className={cn(
            "h-8 w-8 rounded-full border-2 transition",
            value === id ? "scale-110 border-foreground" : "border-transparent",
          )}
          style={{ background: `linear-gradient(135deg, ${a.base}, ${a.end})` }}
        />
      ))}
    </div>
  );
}

export function NumericRange({
  item,
  value,
  onChange,
}: {
  item: SettingItem;
  value: number | null;
  onChange: (v: number | null) => void;
}) {
  const min = item.minimum ?? 0;
  const max = item.maximum ?? Math.max(100, (value ?? 0) * 2);
  const step = item.type === "float" ? (max - min <= 2 ? 0.01 : 0.1) : 1;
  const v = value ?? min;
  const atLow = v <= min;
  const atHigh = v >= max;
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-3">
        <Slider
          className="flex-1"
          min={min}
          max={max}
          step={step}
          value={[v]}
          onValueChange={(x) => onChange(x[0] ?? min)}
        />
        <Input
          type="number"
          className="w-28"
          value={value ?? ""}
          min={min}
          max={max}
          step={step}
          onChange={(e) =>
            onChange(
              e.target.value === ""
                ? null
                : item.type === "int"
                  ? Math.round(Number(e.target.value))
                  : Number(e.target.value),
            )
          }
        />
        {item.unit && <span className="text-xs text-muted-foreground">{item.unit}</span>}
      </div>
      {(item.low_effect || item.high_effect) && (
        <div className="flex justify-between gap-4 text-[11px] text-muted-foreground">
          <span className={cn(atLow && "text-foreground")}>↓ {item.low_effect}</span>
          <span className={cn("text-right", atHigh && "text-foreground")}>
            ↑ {item.high_effect}
          </span>
        </div>
      )}
    </div>
  );
}

export function ValueInput({
  item,
  value,
  onChange,
  catalog,
}: {
  item: SettingItem;
  value: unknown;
  onChange: (v: unknown) => void;
  catalog: Map<string, CatalogModel>;
}) {
  if (!item.editable || item.type === "secret")
    return (
      <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
        <Lock className="h-3.5 w-3.5" />{" "}
        {item.type === "secret"
          ? value
            ? "Set in the environment"
            : "Not set"
          : displayValue(item, value)}{" "}
        — change it in the environment (.env).
      </p>
    );
  switch (item.type) {
    case "bool":
      return <Switch checked={!!value} onCheckedChange={onChange} />;
    case "int":
    case "float":
      return (
        <NumericRange
          item={item}
          value={
            typeof value === "number" ? value : value == null || value === "" ? null : Number(value)
          }
          onChange={onChange}
        />
      );
    case "enum":
      if (item.key === "UI_ACCENT")
        return <SwatchPicker value={String(value ?? "")} onChange={onChange} />;
      return (
        <Select value={String(value ?? "")} onValueChange={onChange}>
          <SelectTrigger className="w-64">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(item.options ?? []).map((o) => (
              <SelectItem key={o} value={o}>
                {item.option_labels?.[o] ?? o}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      );
    case "model":
      return (
        <ModelInput item={item} value={String(value ?? "")} onChange={onChange} catalog={catalog} />
      );
    case "model_list":
      return (
        <ModelListInput
          item={item}
          value={
            Array.isArray(value)
              ? (value as string[])
              : String(value ?? "")
                  .split(",")
                  .map((s) => s.trim())
                  .filter(Boolean)
          }
          onChange={onChange}
          catalog={catalog}
        />
      );
    case "json":
      if (item.key === "UI_NAV_LAYOUT")
        return <NavLayoutEditor value={String(value ?? "")} onChange={onChange} />;
      return (
        <Textarea
          rows={5}
          className="font-mono text-xs"
          value={typeof value === "string" ? value : JSON.stringify(value ?? null, null, 2)}
          onChange={(e) => onChange(e.target.value)}
        />
      );
    default:
      return <Input value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} />;
  }
}

export function SettingTile({
  item,
  value,
  onChange,
  onReset,
  catalog,
  extra,
}: {
  item: SettingItem;
  /** The draft value, or the saved one. */
  value: unknown;
  onChange: (v: unknown) => void;
  onReset?: (() => void) | undefined;
  catalog: Map<string, CatalogModel>;
  extra?: ReactNode;
}) {
  const dirty = !sameValue(value, item.value);
  return (
    <div
      className={cn(
        "space-y-2 rounded-lg border p-3",
        dirty ? "border-primary/50 bg-primary/5" : "border-border",
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{item.label}</span>
        <SourceChip source={item.source} overridden={item.overridden} />
        {item.apply === "restart" && (
          <span className="rounded-full border border-amber-500/30 px-1.5 py-0.5 text-[10px] text-amber-300">
            {item.restart_pending ? "Restart pending" : "Applies after a restart"}
          </span>
        )}
        {item.model_status
          ?.filter((s) => s.status !== "ok")
          .map((s) => (
            <ModelStatusChip key={s.model} status={s} />
          ))}
        <span className="ml-auto font-mono text-[10px] text-muted-foreground">{item.key}</span>
        {item.overridden && onReset && (
          <button
            type="button"
            className="text-muted-foreground hover:text-foreground"
            title={`Back to ${displayValue(item, item.default)}`}
            onClick={onReset}
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      {item.description && <p className="text-xs text-muted-foreground">{item.description}</p>}
      <ValueInput item={item} value={value} onChange={onChange} catalog={catalog} />
      {item.impact && <p className="text-[11px] text-muted-foreground italic">{item.impact}</p>}
      {extra}
    </div>
  );
}
