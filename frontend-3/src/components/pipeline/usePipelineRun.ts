/**
 * Tracks one orchestration run from its events: a `pipeline` event with the layer manifest,
 * then `layer`, `stage`, `sublayer`, `rewind` and `status` events. The same protocol is exported
 * as pure functions, so a background run's replayed log rebuilds the same state.
 */
import { useCallback, useState } from "react";

import type { LayerManifestEntry, LayerRuntime, RewindNote, SubLayer } from "./PipelineTimeline";

export interface PipelineRun {
  manifest: LayerManifestEntry[];
  runtime: Record<string, LayerRuntime>;
  active: string | null;
  status: string | null;
  rewinds: RewindNote[];
  settled: boolean;
  failed: boolean;
  error: string | null;
}

export const EMPTY_PIPELINE: PipelineRun = {
  manifest: [],
  runtime: {},
  active: null,
  status: null,
  rewinds: [],
  settled: false,
  failed: false,
  error: null,
};

type Ev = { type: string; data: unknown };

function obj(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
}

export function upsertSub(subs: SubLayer[], next: SubLayer): SubLayer[] {
  const i = subs.findIndex((s) => s.id === next.id);
  if (i < 0) return [...subs, next];
  const merged = { ...subs[i]!, ...next, summary: next.summary ?? subs[i]!.summary };
  return subs.map((s, j) => (j === i ? merged : s));
}

export function mapRunning(
  rt: Record<string, LayerRuntime>,
  fn: (l: LayerRuntime) => LayerRuntime,
): Record<string, LayerRuntime> {
  const out: Record<string, LayerRuntime> = {};
  for (const [k, v] of Object.entries(rt)) out[k] = v.state === "active" ? fn(v) : v;
  return out;
}

function flatten(entries: LayerManifestEntry[]): LayerManifestEntry[] {
  return entries.flatMap((e) => [e, ...flatten(e.children ?? [])]);
}

export function applyPipelineEvent(state: PipelineRun, ev: Ev): PipelineRun {
  const d = obj(ev.data);
  switch (ev.type) {
    case "pipeline": {
      const layers = (d["layers"] as LayerManifestEntry[] | undefined) ?? [];
      const runtime: Record<string, LayerRuntime> = { ...state.runtime };
      for (const l of flatten(layers)) runtime[l.name] ??= { state: "pending" };
      return { ...state, manifest: layers, runtime };
    }
    case "layer": {
      const name = String(d["name"] ?? "");
      if (!name) return state;
      const prev = state.runtime[name] ?? { state: "pending" };
      const nextState = String(d["state"] ?? prev.state) as LayerRuntime["state"];
      let runtime = { ...state.runtime };
      let active = state.active;
      if (nextState === "active" && prev.state !== "active") {
        // A new layer going active clears the previous one's sub-progress.
        runtime = mapRunning(runtime, (l) => ({ ...l, progress: undefined, detail: undefined }));
        active = name;
      }
      runtime[name] = {
        ...prev,
        state: nextState,
        ms: (d["ms"] as number | undefined) ?? prev.ms,
        summary: (d["summary"] as string | undefined) ?? prev.summary,
        error: (d["error"] as string | undefined) ?? prev.error,
        process: d["process"] ?? prev.process,
        runs: nextState === "active" && prev.state !== "active" ? (prev.runs ?? 0) + 1 : prev.runs,
        startedAt: nextState === "active" && prev.state !== "active" ? Date.now() : prev.startedAt,
        progress: nextState === "active" ? prev.progress : undefined,
      };
      if (active === name && nextState !== "active") active = null;
      return { ...state, runtime, active };
    }
    case "stage": {
      const target = state.active;
      if (!target) return state;
      const prev = state.runtime[target] ?? { state: "active" };
      const fraction = typeof d["fraction"] === "number" ? (d["fraction"] as number) : null;
      return {
        ...state,
        runtime: {
          ...state.runtime,
          [target]: {
            ...prev,
            progress: fraction,
            detail: [d["label"], d["detail"]].filter(Boolean).join(" — ") || prev.detail,
            done: (d["done"] as number | undefined) ?? prev.done,
            total: (d["total"] as number | undefined) ?? prev.total,
          },
        },
      };
    }
    case "sublayer": {
      const parent = String(d["parent"] ?? "");
      if (!parent) return state;
      const prev = state.runtime[parent] ?? { state: "active" };
      const sub: SubLayer = {
        id: String(d["id"] ?? ""),
        state: String(d["state"] ?? "active") as SubLayer["state"],
        label: d["label"] as string | undefined,
        summary: d["summary"] as string | undefined,
        detail: d["detail"] as string | undefined,
        ms: d["ms"] as number | undefined,
        error: d["error"] as string | undefined,
      };
      return {
        ...state,
        runtime: { ...state.runtime, [parent]: { ...prev, subs: upsertSub(prev.subs ?? [], sub) } },
      };
    }
    case "rewind": {
      const note: RewindNote = {
        to: String(d["to"] ?? ""),
        from: String(d["from"] ?? ""),
        round: Number(d["round"] ?? state.rewinds.length + 1),
        reason: (d["reason"] as string | undefined) ?? "",
        reset: (d["reset"] as string[] | undefined) ?? [],
      };
      const runtime = { ...state.runtime };
      for (const r of note.reset ?? []) {
        const prev = runtime[r];
        if (prev) runtime[r] = { ...prev, state: "pending", progress: undefined, subs: [] };
      }
      return { ...state, runtime, rewinds: [...state.rewinds, note] };
    }
    case "status": {
      const msg = typeof ev.data === "string" ? ev.data : (d["message"] as string | undefined);
      return msg ? { ...state, status: msg } : state;
    }
    case "error": {
      const msg = typeof ev.data === "string" ? ev.data : String(d["message"] ?? d["error"] ?? "");
      return { ...state, error: msg || state.error };
    }
    case "run_end":
    case "done": {
      const status = String(d["status"] ?? "completed");
      return status === "failed" || d["error"]
        ? failPipeline(state, (d["error"] as string | undefined) ?? null)
        : settlePipeline(state);
    }
    default:
      return state;
  }
}

/** Everything still running or pending is settled: running → completed, pending → skipped. */
export function settlePipeline(state: PipelineRun): PipelineRun {
  const runtime: Record<string, LayerRuntime> = {};
  for (const [k, v] of Object.entries(state.runtime)) {
    runtime[k] = v.state === "active" ? { ...v, state: "completed", progress: undefined } : v;
  }
  return { ...state, runtime, active: null, settled: true };
}

export function failPipeline(state: PipelineRun, error: string | null): PipelineRun {
  const runtime: Record<string, LayerRuntime> = {};
  for (const [k, v] of Object.entries(state.runtime)) {
    runtime[k] =
      v.state === "active"
        ? { ...v, state: "failed", error: v.error ?? error ?? undefined, progress: undefined }
        : v;
  }
  return {
    ...state,
    runtime,
    active: null,
    settled: true,
    failed: true,
    error: error ?? state.error,
  };
}

export function usePipelineRun() {
  const [state, setState] = useState<PipelineRun>(EMPTY_PIPELINE);
  const apply = useCallback((ev: Ev) => setState((s) => applyPipelineEvent(s, ev)), []);
  const reset = useCallback(() => setState(EMPTY_PIPELINE), []);
  const settle = useCallback(() => setState((s) => settlePipeline(s)), []);
  const fail = useCallback((e: string | null) => setState((s) => failPipeline(s, e)), []);
  return { state, apply, reset, settle, fail };
}
