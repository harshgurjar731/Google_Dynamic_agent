/**
 * A searchable model picker built from the model catalog: each model's capabilities and context
 * window, and whether it fits the job.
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
}

export function findModel(
  catalog: readonly PublicCatalogModel[],
  id: string | null | undefined,
): PublicCatalogModel | null {
  if (!id) return null;
  return catalog.find((m) => m.id === id || m.aliases.includes(id)) ?? null;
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

export function ModelCapabilities({
  capabilities,
  className,
}: {
  capabilities: string[];
  className?: string | undefined;
}) {
  const shown = Array.from(new Set(capabilities.map((c) => CAP_LABEL[c] ?? c)));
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
      {model.context ? (
        <span className="font-mono text-[10px] text-muted-foreground">{ctx(model.context)}</span>
      ) : null}
      <ModelCapabilities capabilities={model.capabilities} />
      {model.deprecated && <span className="text-[10px] text-amber-400">deprecated</span>}
    </span>
  );
}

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
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const models: PickerModel[] = useMemo(() => {
    const seen = new Set<string>();
    const out: PickerModel[] = [];
    for (const c of choices) {
      const m = findModel(catalog, c.value);
      seen.add(c.value);
      out.push({
        id: c.value,
        label: c.label,
        capabilities: m?.capabilities ?? [],
        context: m?.max_context_length,
        deprecated: !!m?.deprecation,
      });
    }
    for (const m of catalog) {
      if (seen.has(m.id)) continue;
      // Retired models and ones that cannot do this job fail when called, so they are not
      // offered; the current value is always kept so an old choice still shows.
      const keep = m.id === value || m.aliases.includes(value);
      if (!keep && (m.retired || (capability && !m.capabilities.includes(capability)))) continue;
      out.push({
        id: m.id,
        label: m.id,
        capabilities: m.capabilities,
        context: m.max_context_length,
        deprecated: !!m.deprecation,
      });
    }
    return out;
  }, [choices, catalog, capability, value]);

  const current = models.find((m) => m.id === value);
  const unknown = !!value && !current && catalog.length > 0;
  const misfit = current && capability && catalog.length > 0 && !fits(current, capability);
  const custom = search.trim();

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
            <span className="truncate">{current?.label ?? (value || placeholder)}</span>
            <ChevronsUpDown className="h-3.5 w-3.5 opacity-50" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-[--radix-popover-trigger-width] min-w-80 p-0" align="start">
          <Command>
            <CommandInput
              placeholder={`Search ${PROVIDER.models} models`}
              value={search}
              onValueChange={setSearch}
            />
            <CommandList>
              <CommandEmpty>No model matches.</CommandEmpty>
              <CommandGroup heading={`${PROVIDER.models} models`}>
                {models.map((m) => (
                  <CommandItem
                    key={m.id}
                    value={`${m.label} ${m.id}`}
                    onSelect={() => {
                      onChange(m.id);
                      setOpen(false);
                    }}
                    className={cn(
                      "flex flex-col items-start gap-0.5",
                      !fits(m, capability) && "opacity-60",
                    )}
                  >
                    <span className="flex w-full items-center gap-2">
                      <Check
                        className={cn("h-3.5 w-3.5", value === m.id ? "opacity-100" : "opacity-0")}
                      />
                      <span className="flex-1 truncate text-sm">{m.label}</span>
                      {m.label !== m.id && (
                        <span className="font-mono text-[10px] text-muted-foreground">{m.id}</span>
                      )}
                    </span>
                    <span className="pl-5.5">
                      <Facts model={m} />
                    </span>
                  </CommandItem>
                ))}
              </CommandGroup>
              {allowCustom && custom && !models.some((m) => m.id === custom) && (
                <CommandGroup heading="Custom">
                  <CommandItem
                    value={`custom ${custom}`}
                    onSelect={() => {
                      onChange(custom);
                      setOpen(false);
                    }}
                  >
                    Use “{custom}”
                  </CommandItem>
                </CommandGroup>
              )}
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {current && current.capabilities.length > 0 && <Facts model={current} />}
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
