/**
 * The run form's model: how each declared input is shown, checked and sent. Mirrors the backend
 * `workflow_inputs/schema.py` and `run_input.py`.
 * - Inference only picks between controls for the declared type: a name never changes the type,
 *   and a file input is always an upload.
 * - Chips are used only for declared scalar lists; records get a JSON or structured editor.
 * - Numeric enums stay numeric. A document cannot be made up, so examples never fill file inputs.
 */
import type { InputField, WorkflowDefinition } from "@/types";

export type Control =
  | "text"
  | "textarea"
  | "email"
  | "url"
  | "date"
  | "datetime"
  | "number"
  | "integer"
  | "money"
  | "percent"
  | "boolean"
  | "select"
  | "chips"
  | "json"
  | "file";

export interface ResolvedField {
  name: string;
  label: string;
  type: string;
  control: Control;
  required: boolean;
  description?: string | undefined;
  options?: Array<string | number> | undefined;
  unit?: string | undefined;
  currency?: string | undefined;
  format?: string | undefined;
  min?: number | undefined;
  max?: number | undefined;
  itemType?: string | undefined;
  schema?: Record<string, unknown> | undefined;
  field: InputField;
  undeclared?: boolean | undefined;
  readers?: string[] | undefined;
}

const TYPE_ALIASES: Record<string, string> = {
  text: "string",
  str: "string",
  textarea: "string",
  int: "integer",
  float: "number",
  double: "number",
  decimal: "number",
  bool: "boolean",
  dict: "object",
  json: "object",
  map: "object",
  list: "array",
  document: "file",
  upload: "file",
  attachment: "file",
};

export function normaliseType(t: unknown): string {
  const s = String(t ?? "string")
    .trim()
    .toLowerCase();
  return (
    TYPE_ALIASES[s] ??
    (["string", "number", "integer", "boolean", "object", "array", "file"].includes(s)
      ? s
      : "string")
  );
}

export function humanise(name: string): string {
  const s = name
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function num(v: unknown): number | undefined {
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
}

export function inferControl(field: InputField): Control {
  const type = normaliseType(field.type);
  const name = field.name.toLowerCase();
  const fmt = String(field["format"] ?? "").toLowerCase();
  const hint = String(field["control"] ?? field["widget"] ?? "").toLowerCase();
  if (type === "file") return "file";
  if (Array.isArray(field.enum) && field.enum.length && type !== "array") return "select";
  if (type === "boolean") return "boolean";
  if (type === "object") return "json";
  if (type === "array") {
    const items = field["items"];
    const it = normaliseType(
      items && typeof items === "object" ? (items as { type?: unknown }).type : items,
    );
    return items &&
      ["string", "number", "integer"].includes(it) &&
      !(items as { properties?: unknown }).properties
      ? "chips"
      : "json";
  }
  if (type === "number" || type === "integer") {
    if (
      hint === "money" ||
      fmt === "currency" ||
      field["currency"] ||
      /(amount|price|cost|total|premium|salary|budget|fee)$/.test(name)
    )
      return "money";
    if (hint === "percent" || fmt === "percent" || /(percent|pct|_rate)$/.test(name))
      return "percent";
    return type === "integer" ? "integer" : "number";
  }
  if (["textarea", "email", "url", "date", "datetime"].includes(hint)) return hint as Control;
  if (fmt === "email" || /(^|_)email$/.test(name)) return "email";
  if (fmt === "url" || fmt === "uri" || /(^|_)(url|link|website)$/.test(name)) return "url";
  if (fmt === "date" || /(^|_)(date|dob|birthday)$|_on$/.test(name)) return "date";
  if (fmt === "datetime" || fmt === "date-time" || /(_at|_time|timestamp)$/.test(name))
    return "datetime";
  if (
    /(description|notes|summary|text|body|message|content|details|comments|instructions|prompt|query|question)$/.test(
      name,
    )
  )
    return "textarea";
  return "text";
}

export function resolveFields(
  def: Pick<WorkflowDefinition, "input_schema" | "steps" | "entry_step" | "variables">,
): ResolvedField[] {
  const declared = (def.input_schema ?? []).filter((f) => f && f.name);
  const out: ResolvedField[] = declared.map((field) => {
    const items = field["items"];
    return {
      name: field.name,
      label: String(field["label"] ?? field["title"] ?? humanise(field.name)),
      type: normaliseType(field.type),
      control: inferControl(field),
      required: field.required !== false,
      description: field.description,
      options: field.enum as Array<string | number> | undefined,
      unit: field["unit"] as string | undefined,
      currency:
        (field["currency"] as string | undefined) ??
        (inferControl(field) === "money" ? "USD" : undefined),
      format: field["format"] as string | undefined,
      min: num(field["min"]) ?? num(field["minimum"]),
      max: num(field["max"]) ?? num(field["maximum"]),
      itemType: items
        ? normaliseType(typeof items === "object" ? (items as { type?: unknown }).type : items)
        : undefined,
      schema: (field["schema"] as Record<string, unknown> | undefined) ?? undefined,
      field,
      readers: readersOf(def, field.name),
    };
  });
  for (const name of undeclaredEntryInputs(def)) {
    out.push({
      name,
      label: humanise(name),
      type: "string",
      control: inferControl({ name, type: "string" }),
      required: true,
      description: "Read by the first step.",
      field: { name, type: "string", required: true },
      undeclared: true,
      readers: readersOf(def, name),
    });
  }
  return out;
}

// ── references ────────────────────────────────────────────────────────────

const REF_RE = /\{{2,}\s*([^{}\s]+?)\s*\}{2,}/g;
const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
const STEP_OUTPUT_RE = /^step_.+_output$/;

function stringsIn(v: unknown, out: string[] = []): string[] {
  if (typeof v === "string") out.push(v);
  else if (Array.isArray(v)) v.forEach((x) => stringsIn(x, out));
  else if (v && typeof v === "object") Object.values(v).forEach((x) => stringsIn(x, out));
  return out;
}

function refsOf(v: unknown): string[] {
  const out: string[] = [];
  for (const s of stringsIn(v)) {
    for (const m of s.matchAll(REF_RE)) {
      const root = (m[1] ?? "").split(/[.[]/)[0]!.replace(/^(input|inputs)\./, "");
      if (root && !out.includes(root)) out.push(root);
    }
  }
  return out;
}

export function readersOf(def: Pick<WorkflowDefinition, "steps">, name: string): string[] {
  return (def.steps ?? []).filter((s) => refsOf(s.config).includes(name)).map((s) => s.id);
}

/** Refs the entry step reads that were never declared. */
export function undeclaredEntryInputs(
  def: Pick<WorkflowDefinition, "input_schema" | "steps" | "entry_step" | "variables">,
): string[] {
  const steps = def.steps ?? [];
  const entry = steps.find((s) => s.id === def.entry_step) ?? steps[0];
  if (!entry) return [];
  const declared = new Set((def.input_schema ?? []).map((f) => f.name));
  const vars = new Set(Object.keys(def.variables ?? {}));
  return refsOf(entry.config).filter(
    (r) => !declared.has(r) && !vars.has(r) && !STEP_OUTPUT_RE.test(r) && NAME_RE.test(r),
  );
}

// ── files ─────────────────────────────────────────────────────────────────

export const ACCEPT_GROUPS: Record<string, { label: string; extensions: string[] }> = {
  pdf: { label: "PDF", extensions: [".pdf"] },
  docx: { label: "Word", extensions: [".docx", ".doc"] },
  pptx: { label: "PowerPoint", extensions: [".pptx", ".ppt"] },
  xlsx: { label: "Excel", extensions: [".xlsx", ".xls"] },
  csv: { label: "CSV", extensions: [".csv", ".tsv"] },
  text: {
    label: "Text",
    extensions: [".txt", ".md", ".markdown", ".json", ".xml", ".html", ".htm", ".rtf"],
  },
  image: {
    label: "Image",
    extensions: [".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"],
  },
  audio: { label: "Audio", extensions: [".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".aac"] },
};
const DEFAULT_ACCEPT = ["pdf", "docx", "text"];

export function acceptOf(field: InputField): string[] {
  const a = (field.accept ?? []).map((x) => String(x).toLowerCase().replace(/^\./, ""));
  const groups = a
    .map((x) =>
      ACCEPT_GROUPS[x]
        ? x
        : Object.keys(ACCEPT_GROUPS).find((g) => ACCEPT_GROUPS[g]!.extensions.includes(`.${x}`)),
    )
    .filter(Boolean) as string[];
  return groups.length ? Array.from(new Set(groups)) : DEFAULT_ACCEPT;
}

export function acceptAttribute(field: InputField): string {
  return acceptOf(field)
    .flatMap((g) => ACCEPT_GROUPS[g]!.extensions)
    .join(",");
}

export function acceptsFile(field: InputField, filename: string): boolean {
  const ext = /\.[^.]+$/.exec(filename.toLowerCase())?.[0] ?? "";
  return !!ext && acceptOf(field).some((g) => ACCEPT_GROUPS[g]!.extensions.includes(ext));
}

export function maxSizeMb(field: InputField): number {
  const v = Number(field["max_size_mb"] ?? 20);
  return Math.max(0.1, Math.min(Number.isFinite(v) ? v : 20, 50));
}

export function maxFiles(field: InputField): number {
  const m = field.multiple as unknown;
  if (!m) return 1;
  if (m === true) return 5;
  const n = Number(m);
  return Number.isFinite(n) ? Math.max(1, Math.min(n, 10)) : 5;
}

export interface DocumentValue {
  $document: {
    library_id: string;
    document_id: string;
    name: string;
    mime?: string | null;
    size?: number | null;
  };
}

export function isDocumentValue(v: unknown): v is DocumentValue {
  return (
    !!v &&
    typeof v === "object" &&
    !!(v as { $document?: unknown }).$document &&
    typeof (v as { $document: unknown }).$document === "object"
  );
}

export function emptyDocuments(v: unknown): boolean {
  if (typeof v === "string") return !v.trim();
  if (Array.isArray(v)) return !v.some(isDocumentValue);
  return !isDocumentValue(v);
}

// ── values ────────────────────────────────────────────────────────────────

export type FieldValue = string | boolean | Array<string | number> | unknown;

export function initialValue(f: ResolvedField): FieldValue {
  const d = f.field.default;
  if (f.control === "file") return maxFiles(f.field) > 1 ? [] : "";
  if (f.control === "boolean") return typeof d === "boolean" ? d : false;
  if (f.control === "chips") return Array.isArray(d) ? d : [];
  if (f.control === "json")
    return d !== undefined ? JSON.stringify(d, null, 2) : f.type === "array" ? "[]" : "{}";
  if (d === undefined || d === null) return "";
  return String(d);
}

export function isEmpty(f: ResolvedField, v: FieldValue): boolean {
  if (f.control === "file") return emptyDocuments(v);
  if (f.control === "boolean") return false;
  if (f.control === "chips") return !Array.isArray(v) || v.length === 0;
  if (f.control === "json") {
    const t = String(v ?? "").trim();
    return !t || t === "{}" || t === "[]";
  }
  return String(v ?? "").trim() === "";
}

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** One message, or null. Same rules as the backend's `run_input.check`. */
export function validate(f: ResolvedField, v: FieldValue): string | null {
  if (isEmpty(f, v)) return f.required ? `${f.label} is required` : null;
  switch (f.control) {
    case "email":
      return EMAIL.test(String(v).trim()) ? null : "Enter an email address";
    case "url":
      return /^https?:\/\/\S+\.\S+/.test(String(v).trim()) ? null : "Enter a full http(s) URL";
    case "date":
      return /^\d{4}-\d{2}-\d{2}$/.test(String(v).trim()) ? null : "Use YYYY-MM-DD";
    case "datetime":
      return Number.isNaN(Date.parse(String(v))) ? "Enter a date and time" : null;
    case "number":
    case "integer":
    case "money":
    case "percent": {
      const n = Number(String(v).replace(/,/g, ""));
      if (!Number.isFinite(n)) return "Enter a number";
      if ((f.control === "integer" || f.type === "integer") && !Number.isInteger(n))
        return "Enter a whole number";
      if (f.min !== undefined && n < f.min) return `At least ${f.min}`;
      if (f.max !== undefined && n > f.max) return `At most ${f.max}`;
      return null;
    }
    case "select":
      return f.options?.some((o) => String(o) === String(v))
        ? null
        : `Choose one of: ${f.options?.join(", ")}`;
    case "chips": {
      const arr = v as Array<string | number>;
      if (
        (f.itemType === "number" || f.itemType === "integer") &&
        !arr.every((x) => Number.isFinite(Number(x)))
      )
        return "Every entry must be a number";
      return null;
    }
    case "json": {
      try {
        const parsed = JSON.parse(String(v));
        if (
          f.type === "object" &&
          (typeof parsed !== "object" || Array.isArray(parsed) || parsed === null)
        )
          return "Must be a JSON object";
        if (f.type === "array" && !Array.isArray(parsed)) return "Must be a JSON list";
        return null;
      } catch {
        return "Not valid JSON";
      }
    }
    default:
      return null;
  }
}

export function toPayload(f: ResolvedField, v: FieldValue): unknown {
  if (isEmpty(f, v)) return undefined;
  switch (f.control) {
    case "boolean":
      return !!v;
    case "number":
    case "money":
    case "percent":
      return Number(String(v).replace(/,/g, ""));
    case "integer":
      return Math.trunc(Number(String(v).replace(/,/g, "")));
    case "select": {
      const hit = f.options?.find((o) => String(o) === String(v));
      return hit ?? v;
    }
    case "chips":
      return f.itemType === "number" || f.itemType === "integer" ? (v as unknown[]).map(Number) : v;
    case "json":
      return JSON.parse(String(v));
    case "file":
      return v;
    default:
      return f.type === "number" || f.type === "integer" ? Number(v) : String(v);
  }
}

export function buildPayload(
  fields: ResolvedField[],
  values: Record<string, FieldValue>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    const p = toPayload(f, values[f.name]);
    if (p !== undefined) out[f.name] = p;
  }
  return out;
}

export function valuesFromPayload(
  fields: ResolvedField[],
  payload: Record<string, unknown>,
): Record<string, FieldValue> {
  const out: Record<string, FieldValue> = {};
  for (const f of fields) {
    const v = payload[f.name];
    if (v === undefined) out[f.name] = initialValue(f);
    else if (f.control === "json") out[f.name] = JSON.stringify(v, null, 2);
    else if (f.control === "chips") out[f.name] = Array.isArray(v) ? v : [];
    else if (f.control === "boolean") out[f.name] = !!v;
    else if (f.control === "file") out[f.name] = v;
    else out[f.name] = typeof v === "string" ? v : String(v);
  }
  return out;
}

// ── examples ──────────────────────────────────────────────────────────────

export function exampleValue(f: ResolvedField): unknown {
  if (f.control === "file") return undefined;
  const ex =
    f.field["example"] ??
    (Array.isArray(f.field["examples"]) ? (f.field["examples"] as unknown[])[0] : undefined);
  return ex;
}

export function prefillValue(f: ResolvedField): FieldValue | undefined {
  const ex = exampleValue(f);
  if (ex === undefined) return undefined;
  return valuesFromPayload([f], { [f.name]: ex })[f.name];
}

export function holdsExample(fields: ResolvedField[]): boolean {
  return fields.some((f) => exampleValue(f) !== undefined);
}

export function examplePayload(
  fields: ResolvedField[],
  variables?: Record<string, unknown>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  const ex = (variables?.["example_input"] ?? variables?.["example"]) as
    Record<string, unknown> | undefined;
  for (const f of fields) {
    if (f.control === "file") continue;
    const v = ex?.[f.name] ?? exampleValue(f);
    if (v !== undefined) out[f.name] = v;
  }
  return out;
}

/** A single-key record wrapping a list, e.g. `{items: [...]}`: the inner list is the collection. */
export function wrappedCollection(
  schema: unknown,
): { key: string; items: Record<string, unknown> } | null {
  if (!schema || typeof schema !== "object") return null;
  const props = (schema as { properties?: Record<string, unknown> }).properties;
  if (!props) return null;
  const keys = Object.keys(props);
  if (keys.length !== 1) return null;
  const inner = props[keys[0]!] as { type?: string; items?: Record<string, unknown> } | undefined;
  return inner?.type === "array" && inner.items ? { key: keys[0]!, items: inner.items } : null;
}
