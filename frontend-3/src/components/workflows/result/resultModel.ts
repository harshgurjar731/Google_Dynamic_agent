/**
 * Turns a workflow run's raw result (every step's output keyed by step id, in run order) into
 * something a person can read: find the answer and peel wrappers. Only structure or long prose is
 * peeled; a small object such as `{"grand_total": 5}` stays labelled.
 */

export interface StepOutput {
  stepId: string;
  value: unknown;
}

export interface ResolvedResult {
  answer: StepOutput | null;
  kind: "prose" | "data" | "empty" | "error";
  steps: StepOutput[];
  raw: unknown;
}

const FENCE = /^\s*```(markdown|md)?\s*\n([\s\S]*?)\n?```\s*$/i;
const JSON_FENCE = /^\s*```json\s*\n([\s\S]*?)\n?```\s*$/i;

export function peel(text: string): unknown {
  const j = JSON_FENCE.exec(text);
  if (j?.[1]) {
    try {
      return JSON.parse(j[1]);
    } catch {
      return j[1];
    }
  }
  const m = FENCE.exec(text);
  if (m?.[2] !== undefined) return m[2];
  const t = text.trim();
  if ((t.startsWith("{") && t.endsWith("}")) || (t.startsWith("[") && t.endsWith("]"))) {
    try {
      return JSON.parse(t);
    } catch {
      return text;
    }
  }
  return text;
}

const WRAPPERS = ["result", "output", "response", "answer", "text", "content", "final_answer"];

export function normaliseValue(value: unknown, depth = 0): unknown {
  if (depth > 4) return value;
  if (typeof value === "string") {
    const p = peel(value);
    return p === value ? value : normaliseValue(p, depth + 1);
  }
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const keys = Object.keys(value as object);
    if (keys.length === 1 && WRAPPERS.includes(keys[0]!)) {
      const inner = (value as Record<string, unknown>)[keys[0]!];
      if (
        typeof inner === "string"
          ? inner.length > 80 || inner.includes("\n")
          : inner && typeof inner === "object"
      ) {
        return normaliseValue(inner, depth + 1);
      }
    }
  }
  return value;
}

export function isVerdict(v: unknown): boolean {
  if (!v || typeof v !== "object" || Array.isArray(v)) return false;
  const keys = Object.keys(v as object);
  return (
    keys.some((k) => ["verdict", "decision", "approved", "passed", "status"].includes(k)) &&
    keys.length <= 6
  );
}

export function isErrorEnvelope(v: unknown): boolean {
  if (!v || typeof v !== "object" || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  return (r["status"] === "error" || r["success"] === false) && (!!r["error"] || !!r["message"]);
}

function isProse(v: unknown): v is string {
  return typeof v === "string" && (v.length > 120 || /\n|^#|\*\*/.test(v));
}

function stepMap(raw: unknown): StepOutput[] {
  let r = raw;
  for (let i = 0; i < 3 && r && typeof r === "object" && !Array.isArray(r); i++) {
    const o = r as Record<string, unknown>;
    const keys = Object.keys(o);
    if (
      keys.length === 1 &&
      (keys[0] === "result" || keys[0] === "output") &&
      o[keys[0]] &&
      typeof o[keys[0]] === "object"
    )
      r = o[keys[0]];
    else break;
  }
  if (!r || typeof r !== "object" || Array.isArray(r))
    return r === undefined || r === null ? [] : [{ stepId: "result", value: normaliseValue(r) }];
  return Object.entries(r as Record<string, unknown>).map(([stepId, value]) => ({
    stepId,
    value: normaliseValue(value),
  }));
}

export function resolveResult(raw: unknown): ResolvedResult {
  const steps = stepMap(raw);
  if (!steps.length) return { answer: null, kind: "empty", steps, raw };
  // Prefer prose from the end: the last thing an agent wrote for a person.
  for (let i = steps.length - 1; i >= 0; i--) {
    const s = steps[i]!;
    if (isProse(s.value)) return { answer: s, kind: "prose", steps, raw };
  }
  const last = steps[steps.length - 1]!;
  if (isErrorEnvelope(last.value)) return { answer: last, kind: "error", steps, raw };
  return { answer: last, kind: typeof last.value === "string" ? "prose" : "data", steps, raw };
}

export function asText(v: unknown): string {
  if (v == null) return "";
  if (typeof v === "string") return v;
  return JSON.stringify(v, null, 2);
}

export function humaniseKey(key: string): string {
  const s = key
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}
