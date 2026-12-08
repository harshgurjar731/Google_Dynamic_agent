/** The persisted history of workflow-planner runs in this browser (per browser, not per user). */
import { create } from "zustand";
import { persist } from "zustand/middleware";

import type { LayerManifestEntry, LayerRuntime } from "@/components/pipeline/PipelineTimeline";
import type { PlannerStep } from "@/components/workflows/PlannerCards";

const MAX_RUNS = 40;

export interface PlannerRun {
  id: string;
  /** The background run id; prevents saving the same run twice. */
  runId?: string | undefined;
  goal: string;
  workflowName?: string | undefined;
  status: "completed" | "failed" | "cancelled";
  createdAt: string;
  detail?: string | undefined;
  /** Absent on entries recorded before the layer timeline existed. */
  manifest?: LayerManifestEntry[] | undefined;
  runtime?: Record<string, LayerRuntime> | undefined;
  steps?: PlannerStep[] | undefined;
}

interface PlannerHistoryState {
  runs: PlannerRun[];
  addRun: (run: Omit<PlannerRun, "id"> & { id?: string }) => void;
  clear: () => void;
}

function newId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

export const usePlannerHistory = create<PlannerHistoryState>()(
  persist(
    (set, get) => ({
      runs: [],
      addRun: (run) => {
        if (run.runId && get().runs.some((r) => r.runId === run.runId)) return;
        set((s) => ({ runs: [{ ...run, id: run.id ?? newId() }, ...s.runs].slice(0, MAX_RUNS) }));
      },
      clear: () => set({ runs: [] }),
    }),
    { name: "agent_planner_history" },
  ),
);
