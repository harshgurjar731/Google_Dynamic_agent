/** Helpers for the Settings page's draft and catalog. Pure. */
import type { CatalogModel, SettingItem, SettingSection, SettingTarget } from "@/api/settings";

/** The same key can exist on both services, so the draft is keyed by both. */
export const draftKey = (target: SettingTarget | string, key: string) => `${target}:${key}`;

export function splitDraftKey(k: string): { target: SettingTarget; key: string } {
  const i = k.indexOf(":");
  return { target: k.slice(0, i) as SettingTarget, key: k.slice(i + 1) };
}

/** A setting's `capability` → the catalog flag it needs (mirrors the backend's CAPABILITY_FLAGS). */
export const CAPABILITY_FLAGS: Record<string, string> = {
  chat: "completion_chat",
  function_calling: "function_calling",
  json: "json_schema",
  moderation: "completion_chat",
  ocr: "ocr",
  document: "document",
  vision: "vision",
  reasoning: "reasoning",
  embedding: "embedding",
  image_generation: "image_generation",
};

/** What a setting's `capability` means, for messages. */
export const CAPABILITY_LABELS: Record<string, string> = {
  chat: "text chat",
  function_calling: "tool calling",
  json: "structured JSON output",
  moderation: "text classification",
  ocr: "reading PDFs and scans",
  document: "reading documents",
  vision: "images as input",
  reasoning: "thinking",
  embedding: "embeddings",
  image_generation: "image generation",
};

export const capabilityFlag = (capability: string | null | undefined) =>
  capability ? (CAPABILITY_FLAGS[capability] ?? capability) : undefined;

/** Whether a catalog model can do what a setting needs (the backend's `catalog.supports`). */
export function supports(
  model: CatalogModel | null | undefined,
  capability: string | null | undefined,
): boolean {
  if (!model) return false;
  if (!capability) return true;
  return !!model.capabilities[capabilityFlag(capability)!];
}

/** The retirement date has passed: calls to the model fail. */
export function isRetired(model: Pick<CatalogModel, "deprecation"> | null | undefined): boolean {
  const t = model?.deprecation ? Date.parse(model.deprecation) : NaN;
  return !Number.isNaN(t) && t <= Date.now();
}

/** id and every alias → the model card. */
export function indexCatalog(models: CatalogModel[] | null | undefined): Map<string, CatalogModel> {
  const out = new Map<string, CatalogModel>();
  for (const m of models ?? []) {
    out.set(m.id, m);
    for (const a of m.aliases ?? []) if (!out.has(a)) out.set(a, m);
  }
  return out;
}

export function sameValue(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (a == null || b == null) return (a ?? "") === (b ?? "");
  return JSON.stringify(a) === JSON.stringify(b);
}

export function formatContext(tokens: number | null | undefined): string {
  if (!tokens) return "";
  if (tokens >= 1_000_000) return `${+(tokens / 1_000_000).toFixed(1)}M tokens`;
  if (tokens >= 1000) return `${Math.round(tokens / 1000)}k tokens`;
  return `${tokens} tokens`;
}

export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "never";
  const t = Date.parse(iso);
  return Number.isNaN(t) ? iso : new Date(t).toLocaleString();
}

export function displayValue(
  item: Pick<SettingItem, "type" | "option_labels" | "unit">,
  value: unknown,
): string {
  if (value == null || value === "") return "—";
  if (item.type === "bool") return value ? "On" : "Off";
  if (Array.isArray(value)) return value.join(", ");
  if (item.type === "enum") return item.option_labels?.[String(value)] ?? String(value);
  if (typeof value === "object") return JSON.stringify(value);
  return `${String(value)}${item.unit ? ` ${item.unit}` : ""}`;
}

export function matchesQuery(item: SettingItem, section: SettingSection, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [
    item.key,
    item.label,
    item.description,
    item.impact,
    section.title,
    ...(item.used_in ?? []),
  ].some((t) => (t ?? "").toLowerCase().includes(q));
}
