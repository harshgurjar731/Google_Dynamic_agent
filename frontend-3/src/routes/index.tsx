/**
 * `/`: the Orchestrator. The user describes what they need; a background run
 * (`runsApi.startAgent`) designs and builds an agent and answers. The page never owns the stream:
 * it folds the run's event log (`lib/runs/connections`) into view state with `reduceAgent`, so
 * opening mid-run, after a reload or long after the end all show the same timeline.
 *
 * This page shows its run's questions itself (`useHostRunQuestions`), so the global question
 * host skips them. Coming back lands on the run still in flight, or on one that finished while
 * the user was away. A user without `orchestrator.use` is redirected by the root guard.
 */
import { useEffect, useMemo, useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  Bot,
  ChevronDown,
  ChevronRight,
  FileBarChart,
  History,
  Loader2,
  MessageSquarePlus,
  Sparkles,
} from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { runsApi, type BackgroundRun } from "@/api/runs";
import { Markdown } from "@/components/chat/Markdown";
import { Composer } from "@/components/chat/Composer";
import { TierSelector } from "@/components/chat/TierSelector";
import {
  AGENT_DECISION_EVENTS,
  agentLayerCards,
  agentLayerRaw,
  AgentDecisions,
  type AgentDecisionStep,
} from "@/components/orchestrator/AgentDecisionCards";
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
import { RuleOutcomeRow } from "@/components/rules/RuleOutcomeRow";
import { PlanningHistory } from "@/components/runs/PlanningHistory";
import { PlanningReport } from "@/components/runs/PlanningReport";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { PlanDecisionPanel } from "@/components/workflows/PlanDecisionPanel";
import { trackStartedRun, type RunEvent } from "@/lib/runs/connections";
import { pendingQuestion, useHostRunQuestions } from "@/lib/runs/questionHosts";
import { useRunOpenRequest } from "@/lib/runs/synthesis";
import { useRunReducer, useRunView } from "@/lib/runs/useRun";
import { parseServerTime } from "@/lib/status";
import { cn } from "@/lib/utils";
import { useRunsStore, type TrackedRun } from "@/stores/runs";
import type { RuleOutcome } from "@/types";

export const Route = createFileRoute("/")({
  head: () => ({ meta: [{ title: "Orchestrator — Agentic AI Design Patterns" }] }),
  component: OrchestratorChat,
});

// ── the reducer ───────────────────────────────────────────────────────

export interface AgentView {
  pipeline: PipelineRun;
  steps: AgentDecisionStep[];
  answer: string;
  thinking: string;
  status: string | null;
  tier: string | null;
  agentId: string | null;
  agentName: string | null;
  conversationId: string | null;
  rules: RuleOutcome[];
  error: string | null;
  ended: boolean;
}

const initView = (): AgentView => ({
  pipeline: EMPTY_PIPELINE,
  steps: [],
  answer: "",
  thinking: "",
  status: null,
  tier: null,
  agentId: null,
  agentName: null,
  conversationId: null,
  rules: [],
  error: null,
  ended: false,
});

const DECISIONS = new Set(AGENT_DECISION_EVENTS);

function obj(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
}

function text(v: unknown): string | null {
  if (typeof v === "string") {
    try {
      const j = JSON.parse(v) as unknown;
      if (j && typeof j === "object" && typeof (j as { message?: unknown }).message === "string")
        return (j as { message: string }).message;
    } catch {
      /* a plain string */
    }
    return v;
  }
  const m = obj(v)["message"];
  return typeof m === "string" ? m : null;
}

export function reduceAgent(s: AgentView, ev: RunEvent): AgentView {
  const pipeline = applyPipelineEvent(s.pipeline, ev);
  let next: AgentView = pipeline === s.pipeline ? s : { ...s, pipeline };
  if (DECISIONS.has(ev.type))
    next = { ...next, steps: [...next.steps, { type: ev.type, data: ev.data, at: ev.seq }] };
  const d = obj(ev.data);
  switch (ev.type) {
    case "text_chunk":
      return { ...next, answer: next.answer + String(ev.data ?? "") };
    case "thinking_chunk":
      return { ...next, thinking: next.thinking + String(ev.data ?? "") };
    case "status":
      return { ...next, status: text(ev.data) };
    case "conversation_id":
      return { ...next, conversationId: String(ev.data ?? "") || null };
    case "agent_config":
      return {
        ...next,
        agentId:
          (d["agent_id"] as string | undefined) ?? (d["id"] as string | undefined) ?? next.agentId,
        agentName: (d["name"] as string | undefined) ?? next.agentName,
        tier: (d["tier"] as string | undefined) ?? next.tier,
      };
    case "rule_outcomes":
      return Array.isArray(ev.data) ? { ...next, rules: ev.data as RuleOutcome[] } : next;
    case "done":
      return {
        ...next,
        agentId: (d["agent_id"] as string | undefined) ?? next.agentId,
        agentName: (d["agent_name"] as string | undefined) ?? next.agentName,
      };
    case "error":
    case "fatal_error":
      return { ...next, error: text(ev.data) ?? "The run failed." };
    case "run_end": {
      const result = obj(d["result"]);
      const failed = d["status"] === "failed" || !!d["error"];
      return {
        ...next,
        ended: true,
        error: (d["error"] as string | null | undefined) ?? next.error,
        agentId: (result["agent_id"] as string | undefined) ?? next.agentId,
        agentName: (result["agent_name"] as string | undefined) ?? next.agentName,
        conversationId: (result["conversation_id"] as string | undefined) ?? next.conversationId,
        pipeline: failed
          ? failPipeline(next.pipeline, (d["error"] as string | null | undefined) ?? null)
          : settlePipeline(next.pipeline),
      };
    }
    default:
      return next;
  }
}

// ── the thread (session storage) ─────────────────────────────────────

const THREAD_KEY = "orchestrator-thread";

function readThread(): string[] {
  try {
    const raw = typeof window === "undefined" ? null : window.sessionStorage.getItem(THREAD_KEY);
    const v = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    // A corrupt store is not worth failing the page over.
    return [];
  }
}

function writeThread(ids: string[]): void {
  try {
    window.sessionStorage.setItem(THREAD_KEY, JSON.stringify(ids));
  } catch {
    /* storage full or blocked */
  }
}

/** The newest agent run still in flight, or one that finished while the user was away. */
function returningRun(runs: Record<string, TrackedRun>): string | null {
  const agentRuns = Object.values(runs)
    .filter((r) => r.kind === "agent")
    .sort((a, b) => parseServerTime(b.created_at) - parseServerTime(a.created_at));
  return (
    (agentRuns.find((r) => r.status === "running") ?? agentRuns.find((r) => !r.seen))?.id ?? null
  );
}

// ── one turn ──────────────────────────────────────────────────────────

function Turn({
  runId,
  latest,
  onView,
  onReport,
}: {
  runId: string;
  latest: boolean;
  onView: (v: AgentView) => void;
  onReport: () => void;
}) {
  const { run, missing } = useRunView(runId);
  const view = useRunReducer(runId, reduceAgent, initView);
  useHostRunQuestions(latest ? runId : null);
  const question = latest ? pendingQuestion(runId) : null;
  const [open, setOpen] = useState(latest);
  useEffect(() => setOpen(latest), [latest]);
  useEffect(() => {
    if (latest) onView(view);
  }, [latest, view, onView]);

  // Until the run's summary loads, a run without a replayed ending counts as live.
  const live = run ? run.status === "running" : !view.ended;
  const query = String(run?.request?.["query"] ?? run?.title ?? "");
  const cards = useMemo(() => agentLayerCards(view.steps), [view.steps]);
  const raw = useMemo(() => agentLayerRaw(view.steps), [view.steps]);

  if (missing)
    return <p className="text-xs text-muted-foreground">This run is no longer available.</p>;
  return (
    <div className="space-y-3">
      {query && (
        <div className="ml-auto max-w-[85%] rounded-2xl bg-primary/10 px-4 py-2.5 text-sm whitespace-pre-wrap">
          {query}
        </div>
      )}
      <div className="rounded-xl border border-border bg-card/60">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-muted-foreground"
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" />
          )}
          {live ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          <span className="truncate">
            {live
              ? (view.status ?? "Working…")
              : view.error
                ? "The run failed"
                : view.agentName
                  ? `Built and ran ${view.agentName}`
                  : "Finished"}
          </span>
          <span className="ml-auto flex items-center gap-2">
            {view.tier && <TierSelector value={view.tier} />}
            <span
              role="button"
              tabIndex={0}
              onClick={(e) => {
                e.stopPropagation();
                onReport();
              }}
              onKeyDown={(e) => e.key === "Enter" && onReport()}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-muted hover:text-foreground"
            >
              <FileBarChart className="h-3.5 w-3.5" /> Report
            </span>
          </span>
        </button>
        {open && (
          <div className="border-t border-border p-3">
            {view.pipeline.manifest.length ? (
              <PipelineTimeline
                manifest={view.pipeline.manifest}
                runtime={view.pipeline.runtime}
                cards={cards}
                raw={raw}
                rewinds={view.pipeline.rewinds}
                status={view.pipeline.status}
              />
            ) : (
              <AgentDecisions steps={view.steps} />
            )}
          </div>
        )}
      </div>
      {question && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
          <PlanDecisionPanel runId={runId} question={question} />
        </div>
      )}
      {view.thinking && (
        <details className="rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground">
          <summary className="cursor-pointer">Reasoning</summary>
          <div className="mt-1 whitespace-pre-wrap">{view.thinking}</div>
        </details>
      )}
      {view.answer && (
        <div className="max-w-none rounded-2xl border border-border bg-card/40 px-4 py-3">
          <Markdown>{view.answer}</Markdown>
          {view.rules.length > 0 && <RuleOutcomeRow outcomes={view.rules} />}
          {view.agentId && (
            <Link
              to="/agents/$id"
              params={{ id: view.agentId }}
              className="mt-2 inline-flex items-center gap-1 text-xs text-primary hover:underline"
            >
              <Bot className="h-3.5 w-3.5" /> Open {view.agentName ?? "the agent"}
            </Link>
          )}
        </div>
      )}
      {view.error && !live && (
        <p className="rounded-lg border border-red-500/30 bg-red-500/5 px-3 py-2 text-sm text-red-300">
          {view.error}
        </p>
      )}
    </div>
  );
}

// ── the page ──────────────────────────────────────────────────────────

function OrchestratorChat() {
  const knowledge = useProcessKnowledge();
  const runs = useRunsStore((s) => s.runs);
  const [thread, setThreadState] = useState<string[]>(() => readThread());
  const [input, setInput] = useState("");
  const [starting, setStarting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [reportId, setReportId] = useState<string | null>(null);
  const [latestView, setLatestView] = useState<AgentView | null>(null);
  const setThread = (ids: string[]) => {
    setThreadState(ids);
    writeThread(ids);
  };

  // Returning: land on the run still in flight, or one that finished while away.
  useEffect(() => {
    if (thread.length) return;
    const id = returningRun(useRunsStore.getState().runs);
    if (id) setThread([id]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useRunOpenRequest(
    (r) => r.kind === "agent",
    (r) => setThread([r.id]),
  );

  const latestId = thread[thread.length - 1] ?? null;
  const latestRun = latestId ? runs[latestId] : undefined;
  const busy = starting || latestRun?.status === "running";

  const start = async () => {
    const query = input.trim();
    if (!query || busy) return;
    setStarting(true);
    try {
      // A follow-up continues with the agent and conversation of the last turn.
      const follow = latestView && !latestView.error ? latestView : null;
      const run: BackgroundRun = await runsApi.startAgent({
        query,
        agent_id: follow?.agentId ?? null,
        conversation_id: follow?.conversationId ?? null,
        process_knowledge: knowledge.request,
      });
      trackStartedRun(run, { seen: true });
      setThread([...thread, run.id]);
      setInput("");
    } catch (e) {
      toast.error(`Could not start: ${errorMessage(e)}`);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="flex h-[calc(100vh-7rem)] min-h-[520px] gap-4">
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-wrap items-center gap-2 pb-3">
          <h1 className="text-lg font-semibold">Orchestrator</h1>
          <span className="text-xs text-muted-foreground">
            Describe what you need; an agent is designed, built and run for it.
          </span>
          <div className="ml-auto flex gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              disabled={!thread.length}
              onClick={() => {
                setThread([]);
                setLatestView(null);
              }}
            >
              <MessageSquarePlus /> New chat
            </Button>
            <Button
              size="sm"
              variant={historyOpen ? "secondary" : "ghost"}
              onClick={() => setHistoryOpen((o) => !o)}
            >
              <History /> History
            </Button>
          </div>
        </div>
        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto pr-1">
          {thread.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
              <Sparkles className="h-10 w-10 text-primary" />
              <h2 className="text-xl font-semibold">What do you need done?</h2>
              <p className="max-w-lg text-sm text-muted-foreground">
                The orchestrator analyses the request, finds or builds the tools, picks a model,
                guardrails and rules, assembles an agent and runs it. Every decision is shown as it
                is made.
              </p>
            </div>
          ) : (
            thread.map((id, i) => (
              <Turn
                key={id}
                runId={id}
                latest={i === thread.length - 1}
                onView={setLatestView}
                onReport={() => setReportId(id)}
              />
            ))
          )}
        </div>
        <Composer
          className="mt-3"
          value={input}
          onChange={setInput}
          onSend={() => void start()}
          busy={busy}
          placeholder={
            latestView?.agentName ? `Follow up with ${latestView.agentName}…` : "Describe the task…"
          }
          above={
            <div className="flex flex-wrap items-center gap-2">
              <TierSelector value={latestView?.tier} />
              <ProcessKnowledgeControl knowledge={knowledge} goal={input} />
            </div>
          }
        />
      </div>
      {historyOpen && (
        <aside
          className={cn(
            "hidden w-80 shrink-0 overflow-y-auto rounded-xl border border-border bg-card/60 p-3 lg:block",
          )}
        >
          <PlanningHistory
            kind="agent"
            onSelect={(r) => {
              trackStartedRun(r);
              setThread([r.id]);
            }}
          />
        </aside>
      )}
      <Dialog open={reportId !== null} onOpenChange={(o) => !o && setReportId(null)}>
        <DialogContent className="max-h-[90vh] max-w-4xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Run report</DialogTitle>
          </DialogHeader>
          {reportId && <PlanningReport runId={reportId} />}
        </DialogContent>
      </Dialog>
    </div>
  );
}
