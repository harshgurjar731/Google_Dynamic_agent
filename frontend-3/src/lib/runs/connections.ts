/**
 * App-owned SSE connections to background runs. Leaving a page never closes a stream;
 * after a reload the stream reopens and replays from the server, and a dropped
 * connection resumes from the last sequence number (event ids make it lossless).
 */
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { eventsUrl, runsApi, type BackgroundRun, type RunStatus } from "@/api/runs";
import { createSSEStream, type SSEEvent } from "@/api/sse";
import { useRunLogVersion, useRunsStore, useRunUiStore } from "@/stores/runs";

export interface RunEvent {
  seq: number;
  type: string;
  data: unknown;
}

export interface RunLog {
  events: RunEvent[];
  lastSeq: number;
  ended: boolean;
}

interface ProgressState {
  visible: string[];
  done: Set<string>;
  sub: number;
  label: string;
  note: string;
}

const logs = new Map<string, RunLog>();
const connections = new Map<string, () => void>();
const retries = new Map<string, { attempt: number; timer: ReturnType<typeof setTimeout> | null }>();
const progress = new Map<string, ProgressState>();
const focusCounts = new Map<string, number>();
/** Runs this browser saw running (only those notify when they finish). */
const sawRunning = new Set<string>();
const finishedListeners = new Set<(run: BackgroundRun, seen: boolean) => void>();

export function getRunLog(id: string): RunLog {
  let log = logs.get(id);
  if (!log) {
    log = { events: [], lastSeq: 0, ended: false };
    logs.set(id, log);
  }
  return log;
}

// A streamed answer can be hundreds of events a second: coalesce re-renders every 50 ms.
const bumped = new Set<string>();
let bumpTimer: ReturnType<typeof setTimeout> | null = null;
function scheduleBump(id: string): void {
  bumped.add(id);
  if (bumpTimer) return;
  bumpTimer = setTimeout(() => {
    bumpTimer = null;
    const ids = Array.from(bumped);
    bumped.clear();
    useRunLogVersion.getState().bump(ids);
  }, 50);
}

// ── focus ─────────────────────────────────────────────────────────────

/** Marks a run as being watched by a page; returns the release function. Focusing mutes its toast. */
export function focusRun(id: string): () => void {
  const n = (focusCounts.get(id) ?? 0) + 1;
  focusCounts.set(id, n);
  useRunUiStore.getState().setFocusCount(id, n);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const left = Math.max(0, (focusCounts.get(id) ?? 1) - 1);
    if (left) focusCounts.set(id, left);
    else focusCounts.delete(id);
    useRunUiStore.getState().setFocusCount(id, left);
  };
}

export function isRunFocused(id: string): boolean {
  return (focusCounts.get(id) ?? 0) > 0;
}

export function onRunFinished(listener: (run: BackgroundRun, seen: boolean) => void): () => void {
  finishedListeners.add(listener);
  return () => finishedListeners.delete(listener);
}

// ── settle ────────────────────────────────────────────────────────────

export function settleRun(
  id: string,
  end: { status?: string; result?: unknown; error?: string | null },
): void {
  const store = useRunsStore.getState();
  const cur = store.runs[id];
  const status = (end.status ?? "completed") as RunStatus;
  const seen = isRunFocused(id);
  const finishedAt = new Date().toISOString();
  if (cur) {
    store.patch(id, {
      status,
      result: end.result ?? cur.result,
      error: end.error ?? null,
      finished_at: cur.finished_at ?? finishedAt,
      seen: cur.seen || seen,
    });
  }
  const log = getRunLog(id);
  log.ended = true;
  if (sawRunning.has(id)) {
    sawRunning.delete(id);
    const run = useRunsStore.getState().runs[id];
    if (run) finishedListeners.forEach((l) => l(run, seen));
  }
}

// ── progress ──────────────────────────────────────────────────────────

export const STEP_VERB: Record<string, string> = {
  model: "Calling model",
  tool: "Running tool",
  step: "Workflow step",
};

function progressOf(id: string): ProgressState {
  let p = progress.get(id);
  if (!p) {
    p = { visible: [], done: new Set(), sub: 0, label: "", note: "" };
    progress.set(id, p);
  }
  return p;
}

function trackProgress(id: string, type: string, data: unknown): void {
  if (!data || typeof data !== "object") return;
  const d = data as Record<string, unknown>;
  const p = progressOf(id);
  if (type === "pipeline") {
    const walk = (entries: unknown) => {
      if (!Array.isArray(entries)) return;
      for (const raw of entries) {
        const e = raw as Record<string, unknown>;
        if (e["stage"]) walk(e["children"]);
        else if (!e["hidden"] && e["name"] && !p.visible.includes(String(e["name"])))
          p.visible.push(String(e["name"]));
      }
    };
    walk(d["layers"]);
  } else if (type === "layer") {
    const name = String(d["name"] ?? "");
    const state = d["state"];
    if (state === "active") {
      p.label = String(d["label"] ?? name.replace(/_/g, " "));
      p.sub = 0;
      p.done.delete(name);
    } else if (state === "completed" || state === "skipped" || state === "failed") {
      p.done.add(name);
      p.sub = 0;
    }
  } else if (type === "status") {
    const msg = d["message"] ?? d["text"];
    if (msg) p.note = String(msg).slice(0, 500);
  } else if (type === "stage") {
    const f = d["fraction"];
    if (typeof f === "number") p.sub = Math.max(0, Math.min(1, f));
    if (d["label"]) p.note = String(d["label"]).slice(0, 500);
  } else if (type === "step" && d["state"] === "running") {
    const verb = STEP_VERB[String(d["kind"] ?? "")];
    p.note = verb ? `${verb}: ${String(d["name"] ?? "")}` : String(d["name"] ?? "");
  } else {
    return;
  }
  const total = p.visible.length;
  const done = p.visible.filter((n) => p.done.has(n)).length;
  useRunsStore.getState().patch(id, {
    progress: { total, done, fraction: fractionOf(p), label: p.label, note: p.note },
  });
}

function fractionOf(p: ProgressState): number {
  const total = p.visible.length;
  if (!total) return 0;
  const done = p.visible.filter((n) => p.done.has(n)).length;
  return Math.min((done + p.sub) / total, 0.99);
}

// ── connections ───────────────────────────────────────────────────────

function parse(ev: SSEEvent): unknown {
  try {
    return JSON.parse(ev.data);
  } catch {
    return ev.data;
  }
}

export function connectRun(id: string): void {
  if (connections.has(id)) return;
  const log = getRunLog(id);
  if (log.ended) return;
  let ended = false;
  const close = createSSEStream(eventsUrl(id, log.lastSeq), {
    onOpen: () => retries.delete(id),
    onEvent: (ev) => {
      const seq = Number(ev.id);
      if (Number.isFinite(seq) && seq <= log.lastSeq) return;
      if (Number.isFinite(seq)) log.lastSeq = seq;
      const data = parse(ev);
      log.events.push({
        seq: Number.isFinite(seq) ? seq : log.events.length + 1,
        type: ev.type,
        data,
      });
      trackProgress(id, ev.type, data);
      if (ev.type === "run_end") {
        ended = true;
        const d = (data ?? {}) as { status?: string; result?: unknown; error?: string | null };
        settleRun(id, d);
      }
      scheduleBump(id);
    },
    onDone: () => {
      connections.delete(id);
      if (!ended) scheduleRetry(id);
    },
    onError: () => {
      connections.delete(id);
      if (!ended) scheduleRetry(id);
    },
  });
  connections.set(id, close);
}

/** Backs off 1000·2^(n-1) ms, capped at 15 s; confirms the run first (404 forgets it). */
function scheduleRetry(id: string): void {
  const r = retries.get(id) ?? { attempt: 0, timer: null };
  if (r.timer) return;
  r.attempt += 1;
  const delay = Math.min(1000 * 2 ** (r.attempt - 1), 15_000);
  r.timer = setTimeout(async () => {
    r.timer = null;
    try {
      const run = await runsApi.get(id);
      useRunsStore.getState().upsert(run);
      if (run.status === "running") connectRun(id);
      else if (!getRunLog(id).ended) connectRun(id); // replay to pick up run_end
    } catch (e) {
      const status = (e as { response?: { status?: number } }).response?.status;
      if (status === 404) forgetRun(id);
      else scheduleRetry(id);
    }
  }, delay);
  retries.set(id, r);
}

export function disconnectRun(id: string): void {
  connections.get(id)?.();
  connections.delete(id);
  const r = retries.get(id);
  if (r?.timer) clearTimeout(r.timer);
  retries.delete(id);
}

export function forgetRun(id: string): void {
  disconnectRun(id);
  logs.delete(id);
  progress.delete(id);
  sawRunning.delete(id);
  useRunsStore.getState().remove(id);
  scheduleBump(id);
}

export async function stopRun(id: string): Promise<void> {
  try {
    await runsApi.cancel(id);
  } catch (e) {
    toast.error(`Could not stop the run: ${errorMessage(e)}`);
  }
}

export function trackStartedRun(run: BackgroundRun, opts: { seen?: boolean } = {}): void {
  useRunsStore.getState().upsert(run, opts.seen !== undefined ? { seen: opts.seen } : {});
  if (run.status === "running") {
    sawRunning.add(run.id);
    connectRun(run.id);
  }
}

/** Makes sure a run is known and its log is loaded (replayed). */
export async function ensureRun(id: string): Promise<BackgroundRun | null> {
  const known = useRunsStore.getState().runs[id];
  if (known && (connections.has(id) || getRunLog(id).events.length)) return known;
  try {
    const run = await runsApi.get(id);
    useRunsStore.getState().upsert(run);
    if (run.status === "running") sawRunning.add(id);
    connectRun(id);
    return run;
  } catch (e) {
    const status = (e as { response?: { status?: number } }).response?.status;
    if (status === 404) forgetRun(id);
    return null;
  }
}

/** Adopts running runs started elsewhere, settles runs that finished unobserved, reconnects running ones. */
export function mergeServerRuns(runs: BackgroundRun[]): void {
  const store = useRunsStore.getState();
  for (const run of runs) {
    const cur = store.runs[run.id];
    if (run.status === "running") {
      store.upsert(run);
      sawRunning.add(run.id);
      connectRun(run.id);
    } else if (cur && cur.status === "running") {
      store.upsert(run);
      settleRun(run.id, { status: run.status, result: run.result, error: run.error ?? null });
    }
  }
}
