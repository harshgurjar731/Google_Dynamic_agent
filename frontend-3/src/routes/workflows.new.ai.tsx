/**
 * `/workflows/new/ai`: the AI workflow planner. A goal (plus optional process knowledge) starts a
 * background workflow-plan run that designs and builds the workflow through the layered pipeline,
 * asking questions on the way. The page folds the run's event log with `reducePlanner`, shows the
 * timeline, planner cards, prerequisites and decisions, keeps a planner history, and then hands
 * off to refinement.
 *
 * This page shows the plan's questions itself. Until the run's summary loads, a run without a
 * replayed ending counts as live. Returning lands on the run in flight, or on one that finished
 * while the user was away, with that run's goal. A failed or interrupted run always has an error
 * row to restart from.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  ChevronLeft,
  ExternalLink,
  FileBarChart,
  History,
  Loader2,
  RotateCcw,
  Sparkles,
  Square,
} from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { runsApi } from "@/api/runs";
import { PipelineTimeline } from "@/components/pipeline/PipelineTimeline";
import {
  applyPipelineEvent,
  EMPTY_PIPELINE,
  failPipeline,
  settlePipeline,
  type PipelineRun,
} from "@/components/pipeline/usePipelineRun";
import {
  ProcessKnowledgeControl,
  useProcessKnowledge,
} from "@/components/processes/ProcessKnowledgeControl";
import { PlanningHistory, type OlderEntry } from "@/components/runs/PlanningHistory";
import { PlanningReport } from "@/components/runs/PlanningReport";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { BuildingBlockLegend } from "@/components/workflows/BuildingBlockLegend";
import { PlanDecisionPanel } from "@/components/workflows/PlanDecisionPanel";
import {
  LegacyPlannerTimeline,
  PLANNER_CARD_EVENTS,
  plannerLayerCards,
  plannerLayerRaw,
  type PlannerStep,
} from "@/components/workflows/PlannerCards";
import { RefineWorkspace } from "@/components/workflows/refine/RefineWorkspace";
import { WorkflowPrerequisites } from "@/components/workflows/WorkflowPrerequisites";
import { stopRun, trackStartedRun, type RunEvent } from "@/lib/runs/connections";
import { pendingQuestion, useHostRunQuestions } from "@/lib/runs/questionHosts";
import { useRunOpenRequest } from "@/lib/runs/synthesis";
import { useRunReducer, useRunView } from "@/lib/runs/useRun";
import { parseServerTime } from "@/lib/status";
import { usePlannerHistory, type PlannerRun } from "@/stores/plannerHistory";
import { useRunsStore, type TrackedRun } from "@/stores/runs";

export const Route = createFileRoute("/workflows/new/ai")({
  head: () => ({ meta: [{ title: "Plan a workflow — Agentic AI Design Patterns" }] }),
  component: AiPlannerPage,
});

// ── the reducer ───────────────────────────────────────────────────────

export interface PlannerView {
  pipeline: PipelineRun;
  steps: PlannerStep[];
  status: string | null;
  workflowName: string | null;
  verified: boolean | null;
  rolledBack: boolean;
  error: string | null;
  runStatus: string | null;
  ended: boolean;
}

const initPlanner = (): PlannerView => ({
  pipeline: EMPTY_PIPELINE,
  steps: [],
  status: null,
  workflowName: null,
  verified: null,
  rolledBack: false,
  error: null,
  runStatus: null,
  ended: false,
});

function obj(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
}

function message(v: unknown): string | null {
  if (typeof v === "string") {
    try {
      const j = obj(JSON.parse(v) as unknown);
      if (typeof j["message"] === "string") return j["message"];
    } catch {
      /* plain text */
    }
    return v;
  }
  const m = obj(v)["message"] ?? obj(v)["error"];
  return typeof m === "string" ? m : null;
}

export function reducePlanner(s: PlannerView, ev: RunEvent): PlannerView {
  const pipeline = applyPipelineEvent(s.pipeline, ev);
  let next: PlannerView = pipeline === s.pipeline ? s : { ...s, pipeline };
  if (PLANNER_CARD_EVENTS.has(ev.type))
    next = { ...next, steps: [...next.steps, { type: ev.type, data: ev.data, at: ev.seq }] };
  const d = obj(ev.data);
  const name = (d["workflow_name"] as string | undefined) ?? (d["name"] as string | undefined);
  switch (ev.type) {
    case "status":
      return { ...next, status: message(ev.data) };
    case "workflow_draft":
    case "workflow_ready":
    case "workflow_accepted":
    case "registered":
    case "compiled":
      return name ? { ...next, workflowName: name } : next;
    case "plan_rolled_back":
      return { ...next, rolledBack: true };
    case "error":
    case "fatal_error":
      return { ...next, error: message(ev.data) ?? "Planning failed." };
    case "run_end": {
      const result = obj(d["result"]);
      const status = String(d["status"] ?? "completed");
      const failed = status !== "completed";
      return {
        ...next,
        ended: true,
        runStatus: status,
        workflowName: (result["workflow_name"] as string | undefined) ?? next.workflowName,
        verified:
          typeof result["verified"] === "boolean" ? (result["verified"] as boolean) : next.verified,
        error:
          (d["error"] as string | null | undefined) ??
          (failed
            ? (next.error ??
              `The run ${status === "interrupted" ? "was interrupted" : "did not finish"}.`)
            : next.error),
        pipeline: failed
          ? failPipeline(next.pipeline, (d["error"] as string | null | undefined) ?? null)
          : settlePipeline(next.pipeline),
      };
    }
    default:
      return next;
  }
}

/** A stored planner-history entry as a view, for runs recorded in this browser. */
export function historyFromWorkflow(entry: PlannerRun): PlannerView {
  return {
    ...initPlanner(),
    pipeline: {
      ...EMPTY_PIPELINE,
      manifest: entry.manifest ?? [],
      runtime: entry.runtime ?? {},
      settled: true,
      failed: entry.status !== "completed",
    },
    steps: entry.steps ?? [],
    workflowName: entry.workflowName ?? null,
    error: entry.status === "completed" ? null : (entry.detail ?? `The run ${entry.status}.`),
    runStatus: entry.status,
    ended: true,
  };
}

function latestPlanRun(runs: Record<string, TrackedRun>): string | null {
  const plans = Object.values(runs)
    .filter((r) => r.kind === "workflow_plan")
    .sort((a, b) => parseServerTime(b.created_at) - parseServerTime(a.created_at));
  return (plans.find((r) => r.status === "running") ?? plans.find((r) => !r.seen))?.id ?? null;
}

// ── the view ──────────────────────────────────────────────────────────

function PlanView({
  view,
  live,
  runId,
  onRestart,
  onReport,
}: {
  view: PlannerView;
  live: boolean;
  runId: string | null;
  onRestart: () => void;
  onReport?: () => void;
}) {
  const ctx = view.workflowName ? { workflowName: view.workflowName } : {};
  const cards = useMemo(() => plannerLayerCards(view.steps, ctx), [view.steps, view.workflowName]); // eslint-disable-line react-hooks/exhaustive-deps
  const raw = useMemo(() => plannerLayerRaw(view.steps), [view.steps]);
  const hasManifest = view.pipeline.manifest.length > 0;
  const question = runId && live ? pendingQuestion(runId) : null;
  const done = !live && view.runStatus === "completed" && !!view.workflowName && !view.rolledBack;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {live ? (
          <Loader2 className="h-4 w-4 animate-spin text-primary" />
        ) : (
          <Sparkles className="h-4 w-4 text-primary" />
        )}
        <span className="text-muted-foreground">
          {live
            ? (view.status ?? "Planning…")
            : done
              ? `Built ${view.workflowName}`
              : (view.status ?? "Finished")}
        </span>
        {view.verified === true && (
          <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-300">
            verified by a dry run
          </span>
        )}
        {onReport && (
          <Button size="sm" variant="ghost" className="ml-auto" onClick={onReport}>
            <FileBarChart /> Report
          </Button>
        )}
      </div>
      {question && runId && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
          <PlanDecisionPanel runId={runId} question={question} />
        </div>
      )}
      {hasManifest && (
        <PipelineTimeline
          manifest={view.pipeline.manifest}
          runtime={view.pipeline.runtime}
          cards={cards}
          raw={raw}
          rewinds={view.pipeline.rewinds}
          status={view.pipeline.status}
        />
      )}
      <LegacyPlannerTimeline steps={view.steps} hasManifest={hasManifest} />
      {view.workflowName && <WorkflowPrerequisites name={view.workflowName} />}
      {!live && view.error && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-red-500/30 bg-red-500/5 px-3 py-2 text-sm text-red-300">
          <span className="min-w-0 flex-1">
            {view.rolledBack
              ? `${view.error} What the plan created was removed again.`
              : view.error}
          </span>
          <Button size="sm" variant="outline" onClick={onRestart}>
            <RotateCcw /> Start again
          </Button>
        </div>
      )}
      {done && view.workflowName && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <Button asChild>
              <Link to="/workflows/$workflowName" params={{ workflowName: view.workflowName }}>
                <ExternalLink /> Open {view.workflowName}
              </Link>
            </Button>
            <Button asChild variant="outline">
              <Link
                to="/workflows/$workflowName/execute"
                params={{ workflowName: view.workflowName }}
              >
                Run it
              </Link>
            </Button>
          </div>
          <RefineWorkspace name={view.workflowName} origin="planner" />
        </div>
      )}
    </div>
  );
}

function LiveRun({
  runId,
  onRestart,
  onReport,
  onEnded,
}: {
  runId: string;
  onRestart: () => void;
  onReport: () => void;
  onEnded: (v: PlannerView, run: TrackedRun | null) => void;
}) {
  const { run, missing } = useRunView(runId);
  const view = useRunReducer(runId, reducePlanner, initPlanner);
  useHostRunQuestions(runId);
  const live = run ? run.status === "running" : !view.ended;
  useEffect(() => {
    if (!live && view.ended) onEnded(view, run);
  }, [live, view, run, onEnded]);
  if (missing)
    return <p className="text-sm text-muted-foreground">This run is no longer available.</p>;
  return (
    <PlanView view={view} live={live} runId={runId} onRestart={onRestart} onReport={onReport} />
  );
}

function AiPlannerPage() {
  const knowledge = useProcessKnowledge();
  const history = usePlannerHistory();
  // Keeps the name list warm for the cards that link workflows.
  useQuery({
    queryKey: QK.workflows(false),
    queryFn: () => workflowsApi.list(false),
    staleTime: 30_000,
  });
  const [goal, setGoal] = useState("");
  const [runId, setRunId] = useState<string | null>(() =>
    latestPlanRun(useRunsStore.getState().runs),
  );
  const run = useRunsStore((s) => (runId ? s.runs[runId] : undefined));
  const [older, setOlder] = useState<PlannerRun | null>(null);
  const [starting, setStarting] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [reportId, setReportId] = useState<string | null>(null);

  // Returning shows that run's goal.
  useEffect(() => {
    const g = (run?.request as { goal?: string } | null | undefined)?.goal;
    if (g && !goal) setGoal(g);
  }, [run, goal]);
  useRunOpenRequest(
    useCallback((r: TrackedRun) => r.kind === "workflow_plan", []),
    useCallback((r: TrackedRun) => {
      setOlder(null);
      setRunId(r.id);
    }, []),
  );

  const start = async (text = goal) => {
    const g = text.trim();
    if (!g) return;
    setStarting(true);
    try {
      const started = await runsApi.startWorkflowPlan(g, knowledge.request);
      trackStartedRun(started, { seen: true });
      setOlder(null);
      setRunId(started.id);
    } catch (e) {
      toast.error(`Could not start planning: ${errorMessage(e)}`);
    } finally {
      setStarting(false);
    }
  };

  const onEnded = useCallback(
    (v: PlannerView, r: TrackedRun | null) => {
      if (!r) return;
      const status =
        v.runStatus === "completed"
          ? "completed"
          : v.runStatus === "cancelled"
            ? "cancelled"
            : "failed";
      history.addRun({
        runId: r.id,
        goal: String((r.request as { goal?: string } | null | undefined)?.goal ?? r.title),
        ...(v.workflowName ? { workflowName: v.workflowName } : {}),
        status,
        createdAt: r.created_at,
        ...(v.error ? { detail: v.error } : {}),
        manifest: v.pipeline.manifest,
        runtime: v.pipeline.runtime,
        steps: v.steps,
      });
    },
    [history],
  );

  const busy = starting || run?.status === "running";
  const olderEntries: OlderEntry[] = history.runs
    .filter((h) => !h.runId)
    .map((h) => ({
      id: h.id,
      title: h.goal,
      createdAt: h.createdAt,
      status: h.status,
      ...(h.workflowName ? { detail: h.workflowName } : {}),
    }));

  return (
    <div className="space-y-5">
      <Link
        to="/workflows/new"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> New workflow
      </Link>
      <PageHeader
        title="Plan a workflow"
        description="Describe the outcome. The planner decomposes it, reuses or builds the agents and activities, wires the data flow and verifies the result."
        actions={
          <Button
            variant={showHistory ? "secondary" : "outline"}
            onClick={() => setShowHistory((s) => !s)}
          >
            <History /> History
          </Button>
        }
      />
      <div className="grid gap-5 xl:grid-cols-[1fr_340px]">
        <div className="min-w-0 space-y-4">
          <div className="space-y-2 rounded-xl border border-border bg-card/60 p-3">
            <Textarea
              rows={4}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              disabled={busy}
              placeholder="When a claim arrives, check the policy is active, score the fraud risk, and route high-risk claims to an adjuster for review."
            />
            <div className="flex flex-wrap items-center gap-2">
              <ProcessKnowledgeControl knowledge={knowledge} goal={goal} />
              <div className="ml-auto flex gap-2">
                {run?.status === "running" && (
                  <Button variant="outline" onClick={() => void stopRun(run.id)}>
                    <Square /> Stop
                  </Button>
                )}
                <Button disabled={!goal.trim() || busy} onClick={() => void start()}>
                  {busy ? <Loader2 className="animate-spin" /> : <Sparkles />}{" "}
                  {busy ? "Planning…" : "Plan it"}
                </Button>
              </div>
            </div>
          </div>
          {older ? (
            <PlanView
              view={historyFromWorkflow(older)}
              live={false}
              runId={null}
              onRestart={() => void start(older.goal)}
            />
          ) : runId ? (
            <LiveRun
              key={runId}
              runId={runId}
              onRestart={() => void start()}
              onReport={() => setReportId(runId)}
              onEnded={onEnded}
            />
          ) : (
            <BuildingBlockLegend />
          )}
        </div>
        {showHistory && (
          <aside className="space-y-3 self-start rounded-xl border border-border bg-card/60 p-3">
            <PlanningHistory
              kind="workflow_plan"
              older={olderEntries}
              onSelect={(r) => {
                trackStartedRun(r);
                setOlder(null);
                setRunId(r.id);
                setGoal(String((r.request as { goal?: string } | null | undefined)?.goal ?? ""));
              }}
              onSelectOlder={(e) => {
                const entry = history.runs.find((h) => h.id === e.id) ?? null;
                setOlder(entry);
                if (entry) setGoal(entry.goal);
              }}
            />
          </aside>
        )}
      </div>
      <Dialog open={reportId !== null} onOpenChange={(o) => !o && setReportId(null)}>
        <DialogContent className="max-h-[90vh] max-w-4xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Planning report</DialogTitle>
          </DialogHeader>
          {reportId && <PlanningReport runId={reportId} />}
        </DialogContent>
      </Dialog>
    </div>
  );
}
