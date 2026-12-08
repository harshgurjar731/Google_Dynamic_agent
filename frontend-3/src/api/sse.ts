/** Fetch-based SSE reader: works for POST and GET, joins multi-line data, tracks id. */
export interface SSEEvent {
  type: string;
  data: string;
  id?: string | undefined;
}

/** Events whose data is a plain string and must never be JSON-parsed. */
export const STRING_EVENTS = new Set([
  "status",
  "text_chunk",
  "thinking_chunk",
  "conversation_id",
  "error",
]);

export function parseEventData<T = unknown>(e: SSEEvent): T | string {
  if (STRING_EVENTS.has(e.type)) return e.data;
  try {
    return JSON.parse(e.data) as T;
  } catch {
    return e.data;
  }
}

export type LiveState =
  "idle" | "connecting" | "live" | "reconnecting" | "closed" | "disconnected" | "error";

export interface SSEOptions {
  method?: "GET" | "POST";
  body?: unknown;
  onEvent: (e: SSEEvent) => void;
  onDone?: () => void;
  onError?: (err: Error) => void;
  onOpen?: () => void;
  signal?: AbortSignal;
}

export function createSSEStream(url: string, opts: SSEOptions): () => void {
  const controller = new AbortController();
  if (opts.signal) {
    if (opts.signal.aborted) controller.abort();
    else opts.signal.addEventListener("abort", () => controller.abort(), { once: true });
  }
  const method = opts.method ?? "GET";

  void (async () => {
    try {
      const init: RequestInit = {
        method,
        headers: {
          Accept: "text/event-stream",
          ...(method === "POST" ? { "Content-Type": "application/json" } : {}),
        },
        credentials: "same-origin",
        signal: controller.signal,
      };
      if (method === "POST") init.body = JSON.stringify(opts.body ?? {});
      const res = await fetch(url, init);
      if (!res.ok || !res.body) {
        const text = await res.text().catch(() => "");
        throw new Error(text || `HTTP ${res.status}`);
      }
      opts.onOpen?.();
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let type = "message";
      let data: string[] = [];
      let id: string | undefined;

      const dispatch = () => {
        if (data.length) opts.onEvent({ type, data: data.join("\n"), id });
        type = "message";
        data = [];
      };
      const handleLine = (raw: string) => {
        const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
        if (line === "") return dispatch();
        if (line.startsWith(":")) return;
        const idx = line.indexOf(":");
        const field = idx === -1 ? line : line.slice(0, idx);
        let value = idx === -1 ? "" : line.slice(idx + 1);
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") type = value || "message";
        else if (field === "data") data.push(value);
        else if (field === "id") id = value;
      };

      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl: number;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          handleLine(buffer.slice(0, nl));
          buffer = buffer.slice(nl + 1);
        }
      }
      if (buffer) handleLine(buffer);
      dispatch();
      opts.onDone?.();
    } catch (err) {
      if ((err as { name?: string })?.name === "AbortError") return;
      opts.onError?.(err instanceof Error ? err : new Error(String(err)));
    }
  })();

  return () => controller.abort();
}
