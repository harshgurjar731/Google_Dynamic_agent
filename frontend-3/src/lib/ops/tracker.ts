/**
 * Live progress for every API request made through axios. Each request carries X-Op-Id;
 * bytes are counted as they move, and if the request is still waiting after a moment the
 * server's progress feed (/api/ops/{id}/events) is opened and streamed into the ops store.
 * Reads stay out of the store unless slow, so polling pages do not re-render the activity UI.
 */
import type { AxiosInstance, AxiosProgressEvent, InternalAxiosRequestConfig } from "axios";

import { api } from "@/api/client";
import { createSSEStream, type SSEEvent } from "@/api/sse";
import { useOpsStore, type OpLayer, type OpStep, type TrackedOp } from "@/stores/ops";

import { describeRequest } from "./describe";

export const FOLLOW_ACTION_AFTER_MS = 300;
export const FOLLOW_READ_AFTER_MS = 1200;
export const LINGER_OK_MS = 2500;
export const LINGER_FAILED_MS = 8000;
export const MAX_STEPS = 60;

interface Pending {
  op: TrackedOp;
  shown: boolean;
  timer: ReturnType<typeof setTimeout> | null;
  close: (() => void) | null;
  lastSeq: number;
}

const pending = new Map<string, Pending>();

function uuid(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto)
    return crypto.randomUUID().replace(/-/g, "");
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
}

function show(p: Pending): void {
  if (p.shown) return;
  p.shown = true;
  useOpsStore.getState().add(p.op);
}

function patch(p: Pending, fn: (op: TrackedOp) => Partial<TrackedOp>): void {
  p.op = { ...p.op, ...fn(p.op) };
  if (p.shown) useOpsStore.getState().patch(p.op.id, () => p.op);
}

function upsertStep(steps: OpStep[], step: OpStep): OpStep[] {
  const i = steps.findIndex((s) => s.id === step.id);
  const next = i >= 0 ? steps.map((s, j) => (j === i ? { ...s, ...step } : s)) : [...steps, step];
  return next.length > MAX_STEPS ? next.slice(next.length - MAX_STEPS) : next;
}

function flattenLayers(entries: unknown): OpLayer[] {
  const out: OpLayer[] = [];
  const walk = (list: unknown) => {
    if (!Array.isArray(list)) return;
    for (const raw of list) {
      const e = raw as Record<string, unknown>;
      if (e["stage"]) walk(e["children"]);
      else if (!e["hidden"] && e["name"]) {
        out.push({
          name: String(e["name"]),
          label: String(e["label"] ?? e["name"]),
          state: "pending",
        });
      }
    }
  };
  walk(entries);
  return out;
}

function applyEvent(p: Pending, ev: SSEEvent): void {
  const seq = Number(ev.id);
  if (Number.isFinite(seq)) {
    if (seq <= p.lastSeq) return;
    p.lastSeq = seq;
  }
  let data: Record<string, unknown> = {};
  try {
    data = JSON.parse(ev.data) as Record<string, unknown>;
  } catch {
    data = { text: ev.data };
  }
  switch (ev.type) {
    case "stage": {
      const label = data["label"] ? String(data["label"]) : undefined;
      const total = Number(data["total"]);
      const done = Number(data["done"]);
      patch(p, (op) => ({
        stage: label ?? op.stage,
        measured:
          Number.isFinite(total) && total > 0
            ? { label: label ?? "", done: Number.isFinite(done) ? done : 0, total }
            : op.measured,
        note: data["detail"] ? String(data["detail"]) : op.note,
      }));
      break;
    }
    case "pipeline":
      patch(p, () => ({ layers: flattenLayers(data["layers"]) }));
      break;
    case "layer": {
      const name = String(data["name"] ?? "");
      const state = String(data["state"] ?? "active") as OpLayer["state"];
      patch(p, (op) => {
        const has = op.layers.some((l) => l.name === name);
        const layer: OpLayer = {
          name,
          label: String(data["label"] ?? name),
          state,
          ms: typeof data["ms"] === "number" ? data["ms"] : undefined,
        };
        return {
          layers: has
            ? op.layers.map((l) =>
                l.name === name ? { ...l, ...layer, label: l.label || layer.label } : l,
              )
            : [...op.layers, layer],
        };
      });
      break;
    }
    case "step": {
      const st = String(data["state"] ?? "running");
      const step: OpStep = {
        id: String(data["n"] ?? data["name"] ?? Math.random()),
        kind: String(data["kind"] ?? "step") as OpStep["kind"],
        name: String(data["name"] ?? ""),
        state: st === "running" ? "active" : st === "done" ? "completed" : (st as OpStep["state"]),
        ms: typeof data["ms"] === "number" ? data["ms"] : undefined,
        error: data["error"] ? String(data["error"]) : undefined,
      };
      patch(p, (op) => ({ steps: upsertStep(op.steps, step) }));
      break;
    }
    case "note":
    case "status":
      patch(p, () => ({
        note: String(data["text"] ?? data["message"] ?? "").slice(0, 500) || undefined,
      }));
      break;
    case "log":
      if (data["level"] === "warning" || data["level"] === "error") {
        patch(p, () => ({ note: String(data["message"] ?? "").slice(0, 500) }));
      }
      break;
    case "op_end":
      p.close?.();
      p.close = null;
      patch(p, () => ({ live: false }));
      break;
    default:
      break;
  }
}

function follow(p: Pending): void {
  if (p.close) return;
  show(p);
  patch(p, () => ({ live: true }));
  p.close = createSSEStream(`/api/ops/${p.op.id}/events?after=${p.lastSeq}`, {
    onEvent: (ev) => applyEvent(p, ev),
    onDone: () => {
      p.close = null;
      patch(p, () => ({ live: false }));
    },
    onError: () => {
      p.close = null;
      patch(p, () => ({ live: false }));
    },
  });
}

function finish(id: string, status: "completed" | "failed", error?: string): void {
  const p = pending.get(id);
  if (!p) return;
  pending.delete(id);
  if (p.timer) clearTimeout(p.timer);
  // Let a final burst of events arrive, then close the feed.
  const close = p.close;
  if (close) setTimeout(close, 400);
  if (!p.shown) return;
  patch(p, () => ({ status, error, finishedAt: Date.now() }));
  setTimeout(
    () => useOpsStore.getState().remove(id),
    status === "failed" ? LINGER_FAILED_MS : LINGER_OK_MS,
  );
}

type TrackedConfig = InternalAxiosRequestConfig & { __opId?: string };

function begin(config: TrackedConfig): TrackedConfig {
  const url = config.url ?? "";
  if (!url.startsWith("/api/") || url.startsWith("/api/ops/")) return config;
  const method = (config.method ?? "get").toUpperCase();
  const id = uuid();
  config.__opId = id;
  config.headers.set("X-Op-Id", id);
  const background = method === "GET";
  const op: TrackedOp = {
    id,
    method,
    url,
    label: describeRequest(method, url),
    background,
    startedAt: Date.now(),
    status: "pending",
    steps: [],
    layers: [],
    live: false,
  };
  const p: Pending = { op, shown: false, timer: null, close: null, lastSeq: 0 };
  pending.set(id, p);
  if (!background) show(p);

  const userUp = config.onUploadProgress;
  config.onUploadProgress = (e: AxiosProgressEvent) => {
    patch(p, () => ({ upload: { loaded: e.loaded, total: e.total } }));
    userUp?.(e);
  };
  const userDown = config.onDownloadProgress;
  config.onDownloadProgress = (e: AxiosProgressEvent) => {
    patch(p, () => ({ download: { loaded: e.loaded, total: e.total } }));
    userDown?.(e);
  };
  p.timer = setTimeout(
    () => {
      p.timer = null;
      if (pending.has(id)) follow(p);
    },
    background ? FOLLOW_READ_AFTER_MS : FOLLOW_ACTION_AFTER_MS,
  );
  return config;
}

let installed = false;

export function installOpTracking(instance: AxiosInstance = api): void {
  if (installed || typeof window === "undefined") return;
  installed = true;
  instance.interceptors.request.use((config) => begin(config as TrackedConfig));
  instance.interceptors.response.use(
    (res) => {
      const id = (res.config as TrackedConfig).__opId;
      if (id) finish(id, "completed");
      return res;
    },
    (error: {
      config?: TrackedConfig;
      message?: string;
      response?: { data?: { detail?: unknown } };
    }) => {
      const id = error.config?.__opId;
      if (id) {
        const detail = error.response?.data?.detail;
        finish(
          id,
          "failed",
          typeof detail === "string" ? detail : (error.message ?? "Request failed"),
        );
      }
      return Promise.reject(error);
    },
  );
}
