/**
 * Refine with AI, live: the fix plan and its progress while a turn (a `workflow_refine` background
 * run) runs. The backend re-publishes the whole plan as each item moves, and the view is rebuilt
 * from the run's events, so a reload mid-run shows the same progress.
 */
import {
  CheckCircle2,
  Circle,
  Code2,
  Loader2,
  MinusCircle,
  PencilLine,
  ShieldCheck,
  XCircle,
} from "lucide-react";

import {
  EMPTY_PIPELINE,
  applyPipelineEvent,
  type PipelineRun,
} from "@/components/pipeline/usePipelineRun";
import { PipelineTimeline } from "@/components/pipeline/PipelineTimeline";
import type { RunEvent } from "@/lib/runs/connections";
import { useRunReducer, useTrackedRun } from "@/lib/runs/useRun";
import { cn } from "@/lib/utils";
import type { FixPlanItem } from "@/types";

interface RefineState {
  pipeline: PipelineRun;
  items: FixPlanItem[];
  diagnosis: { execution_id?: string | null; status?: string | null; error?: string | null } | null;
  revisionId: string | null;
}

const PIPELINE_EVENTS = new Set(["pipeline", "layer", "stage", "sublayer", "rewind", "status"]);

export function reduceRefine(state: RefineState, ev: RunEvent): RefineState {
  const data = (ev.data ?? {}) as Record<string, unknown>;
  if (PIPELINE_EVENTS.has(ev.type))
    return { ...state, pipeline: applyPipelineEvent(state.pipeline, ev) };
  if (ev.type === "fix_plan")
    return {
      ...state,
      items: (data["items"] as FixPlanItem[] | undefined) ?? state.items,
      diagnosis: (data["diagnosis"] as RefineState["diagnosis"]) ?? state.diagnosis,
    };
  if (ev.type === "revision_proposed")
    return { ...state, revisionId: (data["id"] as string | undefined) ?? null };
  return state;
}

const initRefine = (): RefineState => ({
  pipeline: EMPTY_PIPELINE,
  items: [],
  diagnosis: null,
  revisionId: null,
});

function StatusIcon({ status }: { status: FixPlanItem["status"] }) {
  switch (status) {
    case "completed":
      return <CheckCircle2 className="h-4 w-4 text-emerald-400" />;
    case "failed":
      return <XCircle className="h-4 w-4 text-red-400" />;
    case "in_progress":
      return <Loader2 className="h-4 w-4 animate-spin text-primary" />;
    case "skipped":
      return <MinusCircle className="h-4 w-4 text-muted-foreground" />;
    default:
      return <Circle className="h-4 w-4 text-muted-foreground" />;
  }
}

const KIND_ICON: Record<string, typeof Code2> = {
  edit: PencilLine,
  code: Code2,
  check: ShieldCheck,
};
const KIND_ORDER: Record<string, number> = { edit: 0, code: 1, check: 2 };

/** One item per workflow edit and per activity code fix, then the checks. */
export function FixPlanList({ items, className }: { items: FixPlanItem[]; className?: string }) {
  const sorted = [...items].sort((a, b) => (KIND_ORDER[a.kind] ?? 1) - (KIND_ORDER[b.kind] ?? 1));
  if (!sorted.length) return null;
  const done = items.filter((i) => i.status === "completed").length;
  return (
    <div className={cn("space-y-1.5", className)}>
      <p className="eyebrow">
        Fix plan{" "}
        <span className="text-muted-foreground">
          · {done}/{items.length}
        </span>
      </p>
      <ul className="space-y-1">
        {sorted.map((it) => {
          const KindIcon = KIND_ICON[it.kind] ?? PencilLine;
          return (
            <li
              key={it.id}
              className="flex items-start gap-2 rounded-md border border-border bg-card/40 px-2.5 py-1.5"
            >
              <StatusIcon status={it.status} />
              <div className="min-w-0 flex-1">
                <p className="flex items-center gap-1.5 text-sm">
                  <KindIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate">{it.title}</span>
                </p>
                {it.detail && <p className="text-[11px] text-muted-foreground">{it.detail}</p>}
                {it.note && (
                  <p
                    className={cn(
                      "text-[11px]",
                      it.status === "failed" ? "text-red-300" : "text-muted-foreground",
                    )}
                  >
                    {it.note}
                  </p>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** A refine turn while it runs: its pipeline timeline and the fix plan. */
export function RefineRunTurn({ runId }: { runId: string }) {
  const run = useTrackedRun(runId);
  const state = useRunReducer(runId, reduceRefine, initRefine);
  return (
    <div className="space-y-3">
      {state.diagnosis?.error && (
        <p className="rounded-md bg-red-500/10 px-2.5 py-1.5 text-xs text-red-300">
          The last run failed: {state.diagnosis.error}
        </p>
      )}
      {state.pipeline.manifest.length > 0 ? (
        <PipelineTimeline
          manifest={state.pipeline.manifest}
          runtime={state.pipeline.runtime}
          rewinds={state.pipeline.rewinds}
          status={state.pipeline.status}
        />
      ) : (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />{" "}
          {run?.progress?.label ?? "Reading the workflow…"}
        </p>
      )}
      <FixPlanList items={state.items} />
    </div>
  );
}
