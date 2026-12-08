/** Helpers for the Settings page's draft and catalog. Pure. */
import type { CatalogModel, SettingItem, SettingSection, SettingTarget } from "@/api/settings";

/** The same key can exist on both services, so the draft is keyed by both. */
export const draftKey = (target: SettingTarget | string, key: string) => `${target}:${key}`;

export function splitDraftKey(k: string): { target: SettingTarget; key: string } {
  const i = k.indexOf(":");
  return { target: k.slice(0, i) as SettingTarget, key: k.slice(i + 1) };
}

/** Whether a catalog model has a capability flag (the backend's CAPABILITY_FLAGS names). */
export function supports(
  model: CatalogModel | null | undefined,
  capability: string | null | undefined,
): boolean {
  if (!model) return false;
  if (!capability) return true;
  const flag = capability === "chat" ? "chat" : capability;
  return !!model.capabilities[flag] || !!model.capabilities[capability];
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
