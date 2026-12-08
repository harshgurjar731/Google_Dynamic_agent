/**
 * Captures the original Error out of band so server.ts can recover the stack after
 * h3 swallows it (h3's HTTPError serialises without a stack or cause). Also expands
 * Error arguments to console.error into message, stack and cause chains.
 * Side effects at import.
 */
const TTL_MS = 5000;
const MAX_LEN = 8000;
const MAX_DEPTH = 5;

let last: { error: unknown; at: number } | null = null;

function record(error: unknown): void {
  last = { error, at: Date.now() };
}

function safeStringify(value: unknown): string {
  const seen = new WeakSet<object>();
  try {
    return JSON.stringify(value, (_k, v: unknown) => {
      if (typeof v === "object" && v !== null) {
        if (seen.has(v)) return "[Circular]";
        seen.add(v);
      }
      return typeof v === "bigint" ? v.toString() : v;
    });
  } catch {
    return String(value);
  }
}

export function describeError(error: unknown): string {
  const parts: string[] = [];
  let cur: unknown = error;
  for (let depth = 0; cur !== undefined && cur !== null && depth < MAX_DEPTH; depth++) {
    const prefix = depth ? "Caused by: " : "";
    if (cur instanceof Error) {
      const status =
        (cur as { status?: unknown; statusCode?: unknown }).status ??
        (cur as { statusCode?: unknown }).statusCode;
      parts.push(
        `${prefix}${cur.name}: ${cur.message}${status ? ` (status ${String(status)})` : ""}`,
      );
      if (cur.stack) parts.push(cur.stack.split("\n").slice(1).join("\n"));
      cur = (cur as { cause?: unknown }).cause;
    } else {
      parts.push(prefix + (typeof cur === "string" ? cur : safeStringify(cur)));
      break;
    }
  }
  const text = parts.join("\n");
  return text.length > MAX_LEN ? `${text.slice(0, MAX_LEN)}…` : text;
}

/** Returns the last captured error once, within the TTL. */
export function consumeLastCapturedError(): unknown {
  if (!last || Date.now() - last.at > TTL_MS) {
    last = null;
    return undefined;
  }
  const { error } = last;
  last = null;
  return error;
}

const original = console.error.bind(console);
console.error = (...args: unknown[]) => {
  const expanded = args.map((a) => {
    if (a instanceof Error) {
      record(a);
      return describeError(a);
    }
    return a;
  });
  original(...expanded);
};

const g = globalThis as unknown as {
  addEventListener?: (type: string, fn: (e: unknown) => void) => void;
  process?: { on?: (ev: string, fn: (e: unknown) => void) => void };
};
if (typeof g.addEventListener === "function") {
  g.addEventListener("error", (e) => record((e as { error?: unknown }).error ?? e));
  g.addEventListener("unhandledrejection", (e) => record((e as { reason?: unknown }).reason));
}
if (g.process && typeof g.process.on === "function") {
  g.process.on("uncaughtException", record);
  g.process.on("unhandledRejection", record);
}
