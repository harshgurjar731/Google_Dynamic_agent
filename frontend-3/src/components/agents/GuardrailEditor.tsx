/**
 * The editor for an agent's guardrails: moderation categories with thresholds, and switches.
 * The backend keeps the first guardrail entry; v2 has the full category list, v1 the older one.
 * A threshold of 1 never blocks; lower blocks sooner.
 */
import { ModelPicker } from "@/components/shared/ModelPicker";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useModelConfig } from "@/lib/models";
import type {
  GuardrailCategoryThresholds,
  GuardrailConfig,
  GuardrailModerationConfig,
} from "@/types";

const V1 = [
  "sexual",
  "hate_and_discrimination",
  "violence_and_threats",
  "dangerous_and_criminal_content",
  "selfharm",
  "health",
  "financial",
  "law",
  "pii",
];
const V2 = [
  "sexual",
  "hate_and_discrimination",
  "violence_and_threats",
  "dangerous",
  "criminal",
  "selfharm",
  "health",
  "financial",
  "law",
  "pii",
  "jailbreaking",
];

const HELP: Record<string, string> = {
  sexual: "Sexually explicit content.",
  hate_and_discrimination: "Hateful or demeaning content about a protected group.",
  violence_and_threats: "Threats or glorification of violence.",
  dangerous_and_criminal_content: "Dangerous or illegal acts.",
  dangerous: "Weapons, explosives, hazardous substances.",
  criminal: "Fraud, theft, hacking, evading the law.",
  selfharm: "Suicide, self-harm, eating disorders.",
  health: "Personal medical advice.",
  financial: "Personal investment, tax or financial advice.",
  law: "Personal legal advice.",
  pii: "Personal data identifying a private individual.",
  jailbreaking: "Attempts to override the assistant's instructions.",
};

/** The backend's MODERATION_MODEL default (the small tier); 2.5 Flash-Lite is retired. */
export const DEFAULT_MODERATION_MODEL = "gemini-3.5-flash-lite";

export function emptyModeration(): GuardrailModerationConfig {
  return {
    model_name: DEFAULT_MODERATION_MODEL,
    custom_category_thresholds: {},
    ignore_other_categories: false,
    action: "block",
  };
}

/** Which moderation version an entry uses, preferring v2. */
export function activeVersion(g: GuardrailConfig | null | undefined): "v1" | "v2" {
  return g?.moderation_llm_v1 && !g.moderation_llm_v2 ? "v1" : "v2";
}

export function GuardrailEditor({
  value,
  onChange,
}: {
  value: GuardrailConfig[] | null | undefined;
  onChange: (next: GuardrailConfig[] | null) => void;
}) {
  const models = useModelConfig();
  const entry = value?.[0] ?? null;
  const enabled = !!entry;
  const version = activeVersion(entry);
  const mod =
    (version === "v2" ? entry?.moderation_llm_v2 : entry?.moderation_llm_v1) ?? emptyModeration();
  const cats = version === "v2" ? V2 : V1;
  const thresholds: GuardrailCategoryThresholds = mod.custom_category_thresholds ?? {};

  const write = (
    nextMod: GuardrailModerationConfig,
    blockOnError = entry?.block_on_error ?? false,
  ) => {
    onChange([
      version === "v2"
        ? { block_on_error: blockOnError, moderation_llm_v2: nextMod }
        : { block_on_error: blockOnError, moderation_llm_v1: nextMod },
    ]);
  };
  const setThreshold = (cat: string, v: number | null) => {
    const next = { ...thresholds };
    if (v === null) delete next[cat];
    else next[cat] = v;
    write({ ...mod, custom_category_thresholds: next });
  };

  return (
    <div className="space-y-4">
      <label className="flex items-center gap-2 text-sm">
        <Switch
          checked={enabled}
          onCheckedChange={(on) =>
            on
              ? onChange([{ block_on_error: false, moderation_llm_v2: emptyModeration() }])
              : onChange(null)
          }
        />
        Screen this agent's messages
      </label>
      <p className="text-xs text-muted-foreground">
        Runs a moderation model over every input and completion, and blocks a message when a
        category scores at or above its threshold. Categories without a threshold use the default
        (0.5).
      </p>
      {enabled && (
        <>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label className="text-xs">Moderation model</Label>
              <ModelPicker
                value={mod.model_name || models.moderationModel}
                onChange={(m) => write({ ...mod, model_name: m || null })}
                choices={[]}
                catalog={models.allModels}
                capability="completion_chat"
              />
            </div>
            <div className="space-y-2 pt-5">
              <label className="flex items-center gap-2 text-xs">
                <Switch
                  checked={mod.action !== "none"}
                  onCheckedChange={(v) => write({ ...mod, action: v ? "block" : "none" })}
                />
                Block (off: only record the scores)
              </label>
              <label className="flex items-center gap-2 text-xs">
                <Switch checked={!!entry?.block_on_error} onCheckedChange={(v) => write(mod, v)} />
                Block when the check cannot run
              </label>
              <label className="flex items-center gap-2 text-xs">
                <Switch
                  checked={!!mod.ignore_other_categories}
                  onCheckedChange={(v) => write({ ...mod, ignore_other_categories: v })}
                />
                Only check the categories with a threshold
              </label>
            </div>
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            {cats.map((cat) => {
              const v = thresholds[cat];
              return (
                <div
                  key={cat}
                  className="flex items-center gap-2 rounded-md border border-border px-2 py-1.5"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium">{cat.replace(/_/g, " ")}</p>
                    <p className="truncate text-[10px] text-muted-foreground">{HELP[cat]}</p>
                  </div>
                  <Input
                    type="number"
                    min={0}
                    max={1}
                    step={0.05}
                    value={v ?? ""}
                    placeholder="0.5"
                    aria-label={`${cat} threshold`}
                    className="h-7 w-20 text-xs"
                    onChange={(e) =>
                      setThreshold(
                        cat,
                        e.target.value === ""
                          ? null
                          : Math.min(1, Math.max(0, Number(e.target.value))),
                      )
                    }
                  />
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
