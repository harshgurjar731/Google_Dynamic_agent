/**
 * "Test with scenarios" in the builder: the planner's Verify stage for a hand-built or hand-edited
 * workflow, run as a background `workflow_verify` run. The run designs scenarios, dry-runs each
 * with connectors and reviews stubbed, and plans a fix with Refine on failure. Each fix is put to
 * the user through the global question dialog before it is applied.
 */
import { useMemo } from "react";
import { CheckCircle2, CircleDashed, Loader2, XCircle } from "lucide-react";

import {
  agentLayerCards,
  agentLayerRaw,
  AGENT_DECISION_EVENTS,
} from "@/components/orchestrator/AgentDecisionCards";
import {
  EMPTY_PIPELINE,
  applyPipelineEvent,
  failPipeline,
  settlePipeline,
  type PipelineRun,
} from "@/components/pipeline/usePipelineRun";
import { PipelineTimeline } from "@/components/pipeline/PipelineTimeline";
import type { RunEvent } from "@/lib/runs/connections";
import { useRunReducer, useTrackedRun } from "@/lib/runs/useRun";
import { cn } from "@/lib/utils";

import type { PlannerStep } from "./PlannerCards";

interface Scenario {
  name: string;
  description?: string;
  input?: Record<string, unknown>;
  expectations?: Array<Record<string, unknown>>;
}

interface ScenarioOutcome {
  name: string;
  passed: boolean;
  inconclusive?: boolean;
  problems?: string[];
  steps_completed?: number;
}

interface DryRunResult {
  passed: boolean;
  scenarios: ScenarioOutcome[];
  rounds?: number;
  rolled_back?: number;
  expectation_notes?: string[];
  total?: number;
  passed_count?: number;
}

interface VerifyState {
  pipeline: PipelineRun;
  scenarios: Scenario[];
  result: DryRunResult | null;
  steps: PlannerStep[];
}

const PIPELINE_EVENTS = new Set(["pipeline", "layer", "stage", "sublayer", "rewind", "status"]);

function reduce(state: VerifyState, ev: RunEvent): VerifyState {
  const data = (ev.data ?? {}) as Record<string, unknown>;
  let next = state;
  if (PIPELINE_EVENTS.has(ev.type))
    next = { ...next, pipeline: applyPipelineEvent(next.pipeline, ev) };
  if (ev.type === "test_scenarios")
    next = { ...next, scenarios: (data["scenarios"] as Scenario[] | undefined) ?? [] };
  if (ev.type === "dry_run") next = { ...next, result: data as unknown as DryRunResult };
  if (AGENT_DECISION_EVENTS.includes(ev.type))
    next = { ...next, steps: [...next.steps, { type: ev.type, data, at: Date.now() }] };
  return next;
}

/** Folds a verify run's events into the pipeline, the designed scenarios and the result. */
export function useVerifyEvents(runId: string | null | undefined): VerifyState {
  return useRunReducer<VerifyState>(runId, reduce, () => ({
    pipeline: EMPTY_PIPELINE,
    scenarios: [],
    result: null,
    steps: [],
  }));
}

function OutcomeRow({
  scenario,
  outcome,
}: {
  scenario: Scenario;
  outcome: ScenarioOutcome | undefined;
}) {
  const icon = !outcome ? (
    <CircleDashed className="h-4 w-4 text-muted-foreground" />
  ) : outcome.passed ? (
    <CheckCircle2 className="h-4 w-4 text-emerald-400" />
  ) : (
    <XCircle className={cn("h-4 w-4", outcome.inconclusive ? "text-amber-300" : "text-red-400")} />
  );
  return (
    <li className="rounded-md border border-border px-3 py-2">
      <div className="flex items-center gap-2 text-sm font-medium">
        {icon} {scenario.name}
        {outcome?.inconclusive && <span className="text-[10px] text-amber-300">inconclusive</span>}
      </div>
      {scenario.description && (
        <p className="mt-0.5 text-xs text-muted-foreground">{scenario.description}</p>
      )}
      {outcome?.problems && outcome.problems.length > 0 && (
        <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[11px] text-red-300">
          {outcome.problems.slice(0, 6).map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

export function ScenarioTestPanel({ runId }: { runId: string }) {
  const run = useTrackedRun(runId);
  const state = useVerifyEvents(runId);
  const pipeline = useMemo(() => {
    if (!run || run.status === "running") return state.pipeline;
    return run.status === "completed"
      ? settlePipeline(state.pipeline)
      : failPipeline(state.pipeline, run.error ?? null);
  }, [run, state.pipeline]);
  const outcomes = new Map((state.result?.scenarios ?? []).map((o) => [o.name, o]));
  const cards = agentLayerCards(state.steps);
  const raw = agentLayerRaw(state.steps);

  return (
    <div className="space-y-4">
      {pipeline.manifest.length > 0 ? (
        <PipelineTimeline
          manifest={pipeline.manifest}
          runtime={pipeline.runtime}
          rewinds={pipeline.rewinds}
          status={pipeline.status}
          cards={cards}
          raw={raw}
        />
      ) : (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Starting the test…
        </p>
      )}

      {state.scenarios.length > 0 && (
        <section className="space-y-2">
          <p className="eyebrow">Scenarios</p>
          <ul className="space-y-1.5">
            {state.scenarios.map((s) => (
              <OutcomeRow key={s.name} scenario={s} outcome={outcomes.get(s.name)} />
            ))}
          </ul>
        </section>
      )}

      {state.result && (
        <div
          className={cn(
            "rounded-lg border px-3 py-2 text-sm",
            state.result.passed
              ? "border-emerald-500/40 bg-emerald-500/10"
              : "border-red-500/40 bg-red-500/10",
          )}
        >
          {state.result.passed ? "Every scenario passed." : "Some scenarios failed."}{" "}
          <span className="text-muted-foreground">
            {state.result.passed_count ?? 0}/{state.result.total ?? state.result.scenarios.length}{" "}
            passed
            {state.result.rounds && state.result.rounds > 1
              ? ` · ${state.result.rounds - 1} repair round(s)`
              : ""}
            {state.result.rolled_back ? ` · ${state.result.rolled_back} undone` : ""}
          </span>
          {state.result.expectation_notes && state.result.expectation_notes.length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-xs text-muted-foreground">
              {state.result.expectation_notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {run?.status === "failed" && run.error && <p className="text-sm text-red-400">{run.error}</p>}
    </div>
  );
}
