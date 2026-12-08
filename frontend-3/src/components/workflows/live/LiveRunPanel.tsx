/**
 * A workflow run as it happens: overall progress, every step in order with its live state, where
 * it failed and why, and when it is paused for a person. A FAILED or TIMED_OUT run (not a
 * cancelled or terminated one) carries "Fix with AI" on its failure banner.
 */
import { useMemo, useState } from "react";
import { AlertTriangle, Loader2, PauseCircle, Square } from "lucide-react";
import { toast } from "sonner";

import { executionsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { StatusPill } from "@/components/ui/StatusPill";
import { Button } from "@/components/ui/button";
import { useAllowed } from "@/lib/policy";
import { PROVIDER } from "@/lib/provider";
import { executionStatusIdentity, LIVE_STATE_IDENTITY, statusFrom } from "@/lib/status";
import type { ExecutionDetail, WorkflowDefinition } from "@/types";

import { ExecutionStepTimeline } from "../ExecutionStepTimeline";
import { FixStepButton, FixWithAiButton } from "../FixStepButton";
import { buildLiveRun, isFailedStatus } from "./runModel";

export function LiveRunPanel({
  executionId,
  detail,
  definition,
  workflowName,
  live,
}: {
  executionId: string;
  detail: ExecutionDetail | null;
  definition: WorkflowDefinition | null | undefined;
  workflowName: string;
  live?: string | undefined;
}) {
  const allowed = useAllowed();
  const [stopping, setStopping] = useState(false);
  const run = useMemo(() => buildLiveRun(detail, definition), [detail, definition]);
  const pct = run.total ? Math.round((run.done / run.total) * 100) : 0;
  const failed = isFailedStatus(run.status);

  const stop = async () => {
    setStopping(true);
    try {
      await executionsApi.cancel(executionId);
      toast.success("Stop requested — the run will end after its current step.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setStopping(false);
    }
  };

  return (
    <section className="space-y-3 rounded-xl border border-border bg-card p-4">
      <header className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold">Run progress</h3>
        <StatusPill identity={executionStatusIdentity(run.status)} />
        {live && !run.terminal && (
          <StatusPill identity={statusFrom(LIVE_STATE_IDENTITY, live)} size="xs" />
        )}
        <span className="ml-auto font-mono text-xs text-muted-foreground">
          {run.done}/{run.total} steps
        </span>
        {!run.terminal &&
          allowed(
            "POST",
            `/api/workflows/executions/${encodeURIComponent(executionId)}/cancel`,
          ) && (
            <Button size="xs" variant="outline" onClick={() => void stop()} disabled={stopping}>
              {stopping ? <Loader2 className="animate-spin" /> : <Square />} Stop
            </Button>
          )}
      </header>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div
          className={
            failed ? "h-full bg-red-400" : "h-full bg-primary transition-[width] duration-500"
          }
          style={{ width: `${run.terminal && !failed ? 100 : pct}%` }}
        />
      </div>
      {run.waiting && (
        <p className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-300">
          <PauseCircle className="h-4 w-4" /> Paused at <b>{run.waiting.id}</b> for a person's
          review.
        </p>
      )}
      {failed && (
        <div className="space-y-2 rounded-lg border border-red-500/40 bg-red-500/5 px-3 py-2 text-xs">
          <p className="flex items-start gap-2 text-red-300">
            <AlertTriangle className="mt-px h-4 w-4 shrink-0" />
            <span>
              {run.failedStep ? (
                <>
                  Failed at <b>{run.failedStep.id}</b>
                  {run.failedStep.error
                    ? `: ${run.failedStep.error}`
                    : run.error
                      ? `: ${run.error}`
                      : ""}
                </>
              ) : (
                <>The run failed{run.error ? `: ${run.error}` : ""}</>
              )}
            </span>
          </p>
          {definition && <FixWithAiButton workflowName={workflowName} executionId={executionId} />}
        </div>
      )}
      {!run.total && (
        <p className="text-xs text-muted-foreground">
          Waiting for the {PROVIDER.workflows} worker to report steps…
        </p>
      )}
      <ExecutionStepTimeline
        steps={run.steps}
        actions={(s) =>
          s.state === "failed" ? (
            <FixStepButton
              definition={definition}
              stepId={s.id}
              error={s.error}
              input={s.reported?.input}
              workflowName={workflowName}
              executionId={executionId}
            />
          ) : null
        }
      />
    </section>
  );
}
