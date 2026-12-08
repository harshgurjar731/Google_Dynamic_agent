/** The live state of API requests in flight, behind the activity bar and tray. Never persisted. */
import { create } from "zustand";

export type OpStatus = "pending" | "completed" | "failed";
export type OpStepState = "active" | "completed" | "failed" | "skipped";

export interface OpStep {
  id: string;
  kind: "stage" | "tool" | "step" | "model";
  name: string;
  state: OpStepState;
  ms?: number | undefined;
  error?: string | undefined;
}

export interface OpLayer {
  name: string;
  label: string;
  state: "pending" | "active" | "completed" | "skipped" | "failed";
  ms?: number | undefined;
}

export interface Bytes {
  loaded: number;
  total?: number | undefined;
}

export interface TrackedOp {
  id: string;
  method: string;
  url: string;
  /** What the user did, in words. */
  label: string;
  /** A read: shown only once slow. */
  background: boolean;
  startedAt: number;
  finishedAt?: number | undefined;
  status: OpStatus;
  error?: string | undefined;
  upload?: Bytes | undefined;
  download?: Bytes | undefined;
  stage?: string | undefined;
  /** The last stage that reported a count. */
  measured?: { label: string; done: number; total: number } | undefined;
  steps: OpStep[];
  layers: OpLayer[];
  note?: string | undefined;
  /** The progress stream is open. */
  live: boolean;
}

interface OpsState {
  ops: Record<string, TrackedOp>;
  add: (op: TrackedOp) => void;
  patch: (id: string, fn: (op: TrackedOp) => Partial<TrackedOp> | TrackedOp) => void;
  remove: (id: string) => void;
}

export const useOpsStore = create<OpsState>((set) => ({
  ops: {},
  add: (op) => set((s) => ({ ops: { ...s.ops, [op.id]: op } })),
  patch: (id, fn) =>
    set((s) => {
      const cur = s.ops[id];
      if (!cur) return s;
      return { ops: { ...s.ops, [id]: { ...cur, ...fn(cur) } } };
    }),
  remove: (id) =>
    set((s) => {
      if (!s.ops[id]) return s;
      const next = { ...s.ops };
      delete next[id];
      return { ops: next };
    }),
}));
