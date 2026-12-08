/**
 * The background runs this browser knows about (persisted summaries, so a reload can
 * reattach), per-tab view state, and a log-version counter that re-renders views on
 * new events. The event logs themselves live in lib/runs/connections.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

import type { BackgroundRun } from "@/api/runs";

export interface TrackedRun extends BackgroundRun {
  seen: boolean;
}

export const MAX_TRACKED = 30;

/** Request fields needed to reattach; pasted images and attachments are dropped. */
export const PERSISTED_REQUEST_KEYS = [
  "mode",
  "tool_id",
  "purpose",
  "task",
  "error",
  "comment",
  "failing_input",
  "expected_output",
  "update_workflows",
  "workflow_name",
  "instruction",
  "origin",
] as const;

function slimRequest(req: unknown): Record<string, unknown> | null {
  if (!req || typeof req !== "object") return null;
  const src = req as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const k of PERSISTED_REQUEST_KEYS) if (k in src) out[k] = src[k];
  return out;
}

function ts(r: TrackedRun): number {
  return Date.parse(r.finished_at ?? r.updated_at ?? r.created_at ?? "") || 0;
}

/** Never evicts running runs; drops the oldest finished ones first. */
export function capped(runs: Record<string, TrackedRun>): Record<string, TrackedRun> {
  const all = Object.values(runs);
  if (all.length <= MAX_TRACKED) return runs;
  const finished = all.filter((r) => r.status !== "running").sort((a, b) => ts(a) - ts(b));
  const drop = new Set(finished.slice(0, all.length - MAX_TRACKED).map((r) => r.id));
  const next: Record<string, TrackedRun> = {};
  for (const r of all) if (!drop.has(r.id)) next[r.id] = r;
  return next;
}

interface RunsState {
  runs: Record<string, TrackedRun>;
  upsert: (run: BackgroundRun, opts?: { seen?: boolean }) => void;
  patch: (id: string, patch: Partial<TrackedRun>) => void;
  markSeen: (id: string) => void;
  remove: (id: string) => void;
  clearFinished: () => void;
}

export const useRunsStore = create<RunsState>()(
  persist(
    (set) => ({
      runs: {},
      upsert: (run, opts = {}) =>
        set((s) => {
          const prev = s.runs[run.id];
          let next: TrackedRun = { ...prev, ...run, seen: opts.seen ?? prev?.seen ?? false };
          // A poll racing a live run_end must not put a finished run back to running.
          if (prev && prev.status !== "running" && run.status === "running") {
            next = {
              ...next,
              status: prev.status,
              result: prev.result,
              error: prev.error,
              finished_at: prev.finished_at,
            };
          }
          return { runs: capped({ ...s.runs, [run.id]: next }) };
        }),
      patch: (id, patch) =>
        set((s) => {
          const cur = s.runs[id];
          return cur ? { runs: { ...s.runs, [id]: { ...cur, ...patch } } } : s;
        }),
      markSeen: (id) =>
        set((s) => {
          const cur = s.runs[id];
          if (!cur || cur.status === "running" || cur.seen) return s;
          return { runs: { ...s.runs, [id]: { ...cur, seen: true } } };
        }),
      remove: (id) =>
        set((s) => {
          if (!s.runs[id]) return s;
          const next = { ...s.runs };
          delete next[id];
          return { runs: next };
        }),
      clearFinished: () =>
        set((s) => {
          const next: Record<string, TrackedRun> = {};
          for (const r of Object.values(s.runs)) if (r.status === "running") next[r.id] = r;
          return { runs: next };
        }),
    }),
    {
      name: "background_runs",
      version: 1,
      partialize: (s) => ({
        runs: Object.fromEntries(
          Object.entries(s.runs).map(([id, r]) => [id, { ...r, request: slimRequest(r.request) }]),
        ) as Record<string, TrackedRun>,
      }),
    },
  ),
);

interface RunUiState {
  focused: Record<string, number>;
  dismissed: Record<string, boolean>;
  minimized: Record<string, boolean>;
  openRequest: { id: string; kind: string; seq: number } | null;
  setFocusCount: (id: string, count: number) => void;
  dismiss: (id: string) => void;
  setMinimized: (id: string, minimized: boolean) => void;
  requestOpen: (id: string, kind: string) => void;
  clearOpenRequest: () => void;
}

let openSeq = 0;

export const useRunUiStore = create<RunUiState>((set) => ({
  focused: {},
  dismissed: {},
  minimized: {},
  openRequest: null,
  setFocusCount: (id, count) =>
    set((s) => {
      const next = { ...s.focused };
      if (count > 0) next[id] = count;
      else delete next[id];
      return { focused: next };
    }),
  dismiss: (id) => set((s) => ({ dismissed: { ...s.dismissed, [id]: true } })),
  setMinimized: (id, minimized) => set((s) => ({ minimized: { ...s.minimized, [id]: minimized } })),
  requestOpen: (id, kind) =>
    set((s) => {
      const dismissed = { ...s.dismissed };
      delete dismissed[id];
      return { dismissed, openRequest: { id, kind, seq: ++openSeq } };
    }),
  clearOpenRequest: () => set({ openRequest: null }),
}));

interface RunLogVersionState {
  versions: Record<string, number>;
  bump: (ids: Iterable<string>) => void;
}

export const useRunLogVersion = create<RunLogVersionState>((set) => ({
  versions: {},
  bump: (ids) =>
    set((s) => {
      const next = { ...s.versions };
      for (const id of ids) next[id] = (next[id] ?? 0) + 1;
      return { versions: next };
    }),
}));
