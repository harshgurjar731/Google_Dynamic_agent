/**
 * Searchable model pickers built from the model catalog: each model's name, Google's
 * description, what it is best for, its capabilities and context window, and whether it fits
 * the job. `ModelCombobox` renders any list; `ModelPicker` builds the list from the public
 * config (agents, workflows, playground) and the Settings page builds its own per setting.
 */
import { useMemo, useState } from "react";
import { AlertTriangle, Check, ChevronsUpDown } from "lucide-react";

import type { ModelChoice, PublicCatalogModel } from "@/api/settings";
import { Button } from "@/components/ui/button";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { PROVIDER } from "@/lib/provider";
import { cn } from "@/lib/utils";

export interface PickerModel {
  id: string;
  label: string;
  capabilities: string[];
  context?: number | null | undefined;
  deprecated?: boolean | undefined;
  description?: string | undefined;
  bestFor?: string | undefined;
  tier?: string | null | undefined;
  aliases?: string[] | undefined;
  /** Listed under "Recommended" (the configured choices). */
  recommended?: boolean | undefined;
}

/** The bare id: `publishers/google/models/x` → `x`. */
export const bareModelId = (id: string) => (id.includes("/") ? (id.split("/").pop() ?? id) : id);

export function findModel(
  catalog: readonly PublicCatalogModel[],
  id: string | null | undefined,
): PublicCatalogModel | null {
  if (!id) return null;
  const bare = bareModelId(id);
  return catalog.find((m) => m.id === bare || m.aliases.includes(bare)) ?? null;
}

export function modelSupports(
  model: PublicCatalogModel | PickerModel | null | undefined,
  capability: string,
): boolean | null {
  if (!model) return null;
  return model.capabilities.includes(capability);
}

function ctx(n: number | null | undefined): string {
  if (!n) return "";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 ? 1 : 0)}M ctx`;
  return `${Math.round(n / 1000)}K ctx`;
}

function fits(model: PickerModel, capability: string | undefined): boolean {
  return !capability || model.capabilities.includes(capability);
}

const CAP_LABEL: Record<string, string> = {
  completion_chat: "Chat",
  completion_fim: "Code completion",
  json_schema: "JSON",
  reasoning: "Thinking",
  document: "PDF",
  ocr: "OCR",
  tools: "Tools",
  function_calling: "Tools",
  vision: "Vision",
  image: "Images",
  image_generation: "Makes images",
  audio: "Audio",
  video: "Video",
  pdf: "PDF",
  thinking: "Thinking",
  json: "JSON",
  structured_output: "JSON",
  grounding: "Grounding",
  code_execution: "Code",
  embedding: "Embeddings",
};

export const capabilityLabel = (c: string) => CAP_LABEL[c] ?? c.replace(/_/g, " ");

export function ModelCapabilities({
  capabilities,
  className,
}: {
  capabilities: string[];
  className?: string | undefined;
}) {
  const shown = Array.from(new Set(capabilities.map(capabilityLabel)));
  if (!shown.length) return null;
  return (
    <span className={cn("flex flex-wrap gap-1", className)}>
      {shown.map((c) => (
        <span
          key={c}
          className="rounded border border-border bg-muted/40 px-1 py-px text-[10px] text-muted-foreground"
        >
          {c}
        </span>
      ))}
    </span>
  );
}

function Facts({ model }: { model: PickerModel }) {
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {model.tier && (
        <span className="rounded bg-primary/10 px-1 py-px text-[10px] text-primary">
          {model.tier} tier
        </span>
      )}
      {model.context ? (
        <span className="font-mono text-[10px] text-muted-foreground">{ctx(model.context)}</span>
      ) : null}
      <ModelCapabilities capabilities={model.capabilities} />
      {model.deprecated && <span className="text-[10px] text-amber-400">deprecated</span>}
    </span>
  );
}

/** A model's description and best-for line, as shown under a picker. */
export function ModelBlurb({ model }: { model: PickerModel }) {
  if (!model.description && !model.bestFor) return null;
  return (
    <span className="block space-y-0.5 text-[11px] leading-snug text-muted-foreground">
      {model.description && <span className="block">{model.description}</span>}
      {model.bestFor && (
        <span className="block text-foreground/80">
          <span className="text-muted-foreground">Best for: </span>
          {model.bestFor}
        </span>
      )}
    </span>
  );
}

function Row({ m, selected, misfit }: { m: PickerModel; selected: boolean; misfit: boolean }) {
  return (
    <>
      <span className="flex w-full items-center gap-2">
        <Check className={cn("h-3.5 w-3.5 shrink-0", selected ? "opacity-100" : "opacity-0")} />
        <span className="flex-1 truncate text-sm font-medium">{m.label}</span>
        {m.label !== m.id && (
          <span className="font-mono text-[10px] text-muted-foreground">{m.id}</span>
        )}
      </span>
      <span className="block space-y-1 pl-5.5">
        {m.description && (
          <span className="line-clamp-2 block text-[11px] leading-snug text-muted-foreground">
            {m.description}
          </span>
        )}
        <Facts model={m} />
        {misfit && <span className="block text-[10px] text-amber-400">Not suited to this job</span>}
      </span>
    </>
  );
}

/**
 * The searchable list itself. `models` is shown in the given order: "Recommended" first, then
 * the rest, then deprecated ones. The current value is always shown, even when not listed.
 */
export function ModelCombobox({
  value,
  onChange,
  models,
  capability,
  placeholder = "Choose a model",
  disabled = false,
  allowCustom = false,
  allowNone = false,
  noneLabel = "None",
  showDetails = true,
  className,
}: {
  value: string;
  onChange: (id: string) => void;
  models: PickerModel[];
  /** Catalog flag the job needs (e.g. `completion_chat`); unfit models are dimmed. */
  capability?: string | undefined;
  placeholder?: string;
  disabled?: boolean;
  allowCustom?: boolean;
  allowNone?: boolean;
  noneLabel?: string;
  /** Show the chosen model's description and facts under the trigger. */
  showDetails?: boolean;
  className?: string | undefined;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const bare = bareModelId(value);
  const current = models.find((m) => m.id === bare || (m.aliases ?? []).includes(bare));
  const isNone = allowNone && value.toLowerCase() === "none";
  const custom = search.trim();
  const groups = [
    { heading: "Recommended", items: models.filter((m) => m.recommended && !m.deprecated) },
    {
      heading: models.some((m) => m.recommended) ? "Other models" : `${PROVIDER.models} models`,
      items: models.filter((m) => !m.recommended && !m.deprecated),
    },
    { heading: "Deprecated", items: models.filter((m) => m.deprecated) },
  ].filter((g) => g.items.length);
  const pick = (id: string) => {
    onChange(id);
    setOpen(false);
    setSearch("");
  };

  return (
    <div className={cn("space-y-1", className)}>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            role="combobox"
            aria-expanded={open}
            disabled={disabled}
            className="w-full justify-between font-normal"
          >
            <span className="flex min-w-0 items-center gap-2 truncate">
              <span className="truncate">
                {isNone ? noneLabel : (current?.label ?? (value || placeholder))}
              </span>
              {current && current.label !== current.id && (
                <span className="truncate font-mono text-[10px] text-muted-foreground">
                  {current.id}
                </span>
              )}
            </span>
            <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 opacity-50" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-[--radix-popover-trigger-width] min-w-96 p-0" align="start">
          <Command>
            <CommandInput
              placeholder={`Search ${PROVIDER.models} models`}
              value={search}
              onValueChange={setSearch}
            />
            <CommandList className="max-h-96">
              <CommandEmpty>No model matches.</CommandEmpty>
              {allowNone && (
                <CommandGroup>
                  <CommandItem value="none no model disabled" onSelect={() => pick("none")}>
                    <Check className={cn("h-3.5 w-3.5", isNone ? "opacity-100" : "opacity-0")} />
                    {noneLabel}
                  </CommandItem>
                </CommandGroup>
              )}
              {groups.map((g) => (
                <CommandGroup key={g.heading} heading={g.heading}>
                  {g.items.map((m) => (
                    <CommandItem
                      key={m.id}
                      value={[m.label, m.id, ...(m.aliases ?? []), m.description ?? ""].join(" ")}
                      onSelect={() => pick(m.id)}
                      className={cn(
                        "flex flex-col items-start gap-0.5",
                        !fits(m, capability) && "opacity-60",
                      )}
                    >
                      <Row m={m} selected={current?.id === m.id} misfit={!fits(m, capability)} />
                    </CommandItem>
                  ))}
                </CommandGroup>
              ))}
              {allowCustom && custom && !models.some((m) => m.id === custom) && (
                <CommandGroup heading="Custom">
                  <CommandItem value={`custom ${custom}`} onSelect={() => pick(custom)}>
                    Use “{custom}”
                  </CommandItem>
                </CommandGroup>
              )}
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {showDetails && current && (
        <div className="space-y-1">
          <ModelBlurb model={current} />
          {current.capabilities.length > 0 && <Facts model={current} />}
        </div>
      )}
    </div>
  );
}

/** A public catalog entry as a picker row. */
export function toPickerModel(m: PublicCatalogModel, recommended = false): PickerModel {
  return {
    id: m.id,
    label: m.name || m.id,
    capabilities: m.capabilities,
    context: m.max_context_length,
    deprecated: !!m.deprecation,
    description: m.description,
    bestFor: m.best_for,
    tier: m.tier,
    aliases: m.aliases,
    recommended,
  };
}

/** The picker on agent, workflow and playground pages, from `GET /api/settings/public`. */
export function ModelPicker({
  value,
  onChange,
  choices,
  catalog = [],
  capability = "completion_chat",
  placeholder = "Choose a model",
  disabled = false,
  allowCustom = true,
  className,
}: {
  value: string;
  onChange: (id: string) => void;
  choices: ModelChoice[];
  catalog?: readonly PublicCatalogModel[];
  capability?: string | undefined;
  placeholder?: string;
  disabled?: boolean;
  allowCustom?: boolean;
  className?: string | undefined;
}) {
  const models: PickerModel[] = useMemo(() => {
    const seen = new Set<string>();
    const out: PickerModel[] = [];
    for (const c of choices) {
      const m = findModel(catalog, c.value);
      if (m && seen.has(m.id)) continue;
      seen.add(m?.id ?? c.value);
      out.push(
        m
          ? { ...toPickerModel(m, true), id: c.value === m.id ? m.id : c.value }
          : { id: c.value, label: c.label, capabilities: [], recommended: true },
      );
    }
    const sorted = [...catalog].sort((a, b) => (a.order ?? 999) - (b.order ?? 999));
    for (const m of sorted) {
      if (seen.has(m.id)) continue;
      // Retired models and ones that cannot do this job fail when called, so they are not
      // offered; the current value is always kept so an old choice still shows.
      const keep = m.id === value || m.aliases.includes(value);
      if (!keep && (m.retired || (capability && !m.capabilities.includes(capability)))) continue;
      out.push(toPickerModel(m));
    }
    return out;
  }, [choices, catalog, capability, value]);

  const current = models.find((m) => m.id === value || (m.aliases ?? []).includes(value));
  const unknown = !!value && !current && catalog.length > 0;
  const misfit = current && capability && catalog.length > 0 && !fits(current, capability);
  const retired = findModel(catalog, value)?.retired;
  const replacement = findModel(catalog, value)?.replacement;

  return (
    <div className={cn("space-y-1", className)}>
      <ModelCombobox
        value={value}
        onChange={onChange}
        models={models}
        capability={capability}
        placeholder={placeholder}
        disabled={disabled}
        allowCustom={allowCustom}
        showDetails={false}
      />
      {current && current.capabilities.length > 0 && <Facts model={current} />}
      {retired && (
        <p className="flex items-center gap-1 text-[11px] text-red-400">
          <AlertTriangle className="h-3 w-3" /> {value} is retired and no longer answers
          {replacement ? ` — use ${replacement}` : ""}.
        </p>
      )}
      {unknown && (
        <p className="flex items-center gap-1 text-[11px] text-amber-400">
          <AlertTriangle className="h-3 w-3" /> {value} is not in the {PROVIDER.modelCatalog} —
          capabilities unknown.
        </p>
      )}
      {misfit && (
        <p className="flex items-center gap-1 text-[11px] text-amber-400">
          <AlertTriangle className="h-3 w-3" /> This model may not support{" "}
          {CAP_LABEL[capability] ?? capability}.
        </p>
      )}
    </div>
  );
}
