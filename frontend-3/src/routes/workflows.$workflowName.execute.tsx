/**
 * `/workflows/$workflowName/execute`: run a workflow — the prerequisite check, the run form, live
 * progress, human reviews, the result and the execution details.
 *
 * - `?execution=<id>` follows that run (a notification or the executions dashboard links here).
 * - `?review=<id>` opens that review, even one already decided.
 * - Starting a run watches it in `stores/executionWatch`, so a finish is announced anywhere in the
 *   app. One live connection (`useExecutionStream`) feeds the live panel, the result and the monitor.
 * - While the run is live, a pending review for it opens the review dialog, once per review.
 * - A 409 means a blocking prerequisite is unmet: its prerequisite report replaces the cached one.
 */
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { isAxiosError } from "axios";
import { ChevronLeft, Loader2, Play, RotateCcw, Workflow } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { reviewsApi, type ReviewItem } from "@/api/knowledge";
import { QK } from "@/api/queryKeys";
import { HumanReviewDialog } from "@/components/reviews/HumanReviewDialog";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { ExecutionMonitor } from "@/components/workflows/ExecutionMonitor";
import { LiveRunPanel } from "@/components/workflows/live/LiveRunPanel";
import { ExecutionResult } from "@/components/workflows/result/ExecutionResult";
import { WorkflowRunForm } from "@/components/workflows/runForm/WorkflowRunForm";
import { useExecutionStream } from "@/components/workflows/useExecutionStream";
import { WorkflowPrerequisites } from "@/components/workflows/WorkflowPrerequisites";
import { useAllowed } from "@/lib/policy";
import { PROVIDER } from "@/lib/provider";
import { useExecutionWatch } from "@/stores/executionWatch";

export const Route = createFileRoute("/workflows/$workflowName/execute")({
  head: ({ params }) => ({
    meta: [{ title: `Run ${params.workflowName} — Agentic AI Design Patterns` }],
  }),
  validateSearch: (s: Record<string, unknown>): { execution?: string; review?: string } => {
    const out: { execution?: string; review?: string } = {};
    if (typeof s["execution"] === "string" && s["execution"]) out.execution = s["execution"];
    if ((typeof s["review"] === "string" && s["review"]) || typeof s["review"] === "number")
      out.review = String(s["review"]);
    return out;
  },
  component: ExecuteWorkflowPage,
});

function ExecuteWorkflowPage() {
  const { workflowName: name } = Route.useParams();
  const { execution, review: reviewParam } = Route.useSearch();
  const navigate = Route.useNavigate();
  const qc = useQueryClient();
  const allowed = useAllowed();
  const watch = useExecutionWatch((s) => s.watch);
  const markExecutionRead = useExecutionWatch((s) => s.markExecutionRead);

  const wf = useQuery({ queryKey: QK.workflow(name), queryFn: () => workflowsApi.get(name) });
  const stream = useExecutionStream(execution ?? null);
  const live = !!execution && !stream.done;

  // Reviews: one dialog at a time, each pending review opened once.
  const [review, setReview] = useState<ReviewItem | null>(null);
  const shown = useRef(new Set<number>());
  const pending = useQuery({
    queryKey: QK.executionReviews(execution ?? ""),
    queryFn: () => reviewsApi.list("pending", execution),
    enabled: live,
    refetchInterval: live ? 4000 : false,
  });
  useEffect(() => {
    const next = (pending.data ?? []).find((r) => !shown.current.has(r.id));
    if (next && !review) {
      shown.current.add(next.id);
      setReview(next);
    }
  }, [pending.data, review]);
  const linked = useQuery({
    queryKey: QK.review(reviewParam ?? ""),
    queryFn: () => reviewsApi.get(reviewParam!),
    enabled: !!reviewParam,
  });
  useEffect(() => {
    if (linked.data && !shown.current.has(linked.data.id)) {
      shown.current.add(linked.data.id);
      setReview(linked.data);
    }
  }, [linked.data]);
  useEffect(() => {
    if (execution) markExecutionRead(execution);
  }, [execution, markExecutionRead]);

  const run = useMutation({
    mutationFn: (input: Record<string, unknown>) =>
      workflowsApi.execute(name, { input, wait_for_result: false }),
    onSuccess: (r) => {
      if (!r.execution_id) {
        toast.error("The backend accepted the run but returned no execution id.");
        return;
      }
      const engine = r["source"] === "temporal" ? PROVIDER.workflows : "the local engine";
      toast.success(`Run started on ${engine}.`);
      watch({
        execution_id: r.execution_id,
        workflow_name: name,
        status: String(r.status ?? "RUNNING"),
        started_at: new Date().toISOString(),
      });
      void navigate({ search: { execution: r.execution_id }, replace: false });
    },
    onError: (e) => {
      if (isAxiosError(e) && e.response?.status === 409) {
        const detail = (
          e.response.data as { detail?: { message?: string; prerequisites?: unknown } } | undefined
        )?.detail;
        if (detail?.prerequisites)
          qc.setQueryData(QK.workflowPrerequisites(name), detail.prerequisites);
        toast.error(detail?.message ?? "This workflow is not ready to run.");
        return;
      }
      toast.error(`Could not start the run: ${errorMessage(e)}`);
    },
  });

  if (wf.isLoading) {
    return (
      <div className="flex items-center gap-2 p-8 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading {name}…
      </div>
    );
  }
  if (wf.isError && !(isAxiosError(wf.error) && wf.error.response?.status === 404)) {
    return (
      <ErrorState
        title={`Could not load ${name}`}
        error={wf.error}
        onRetry={() => void wf.refetch()}
      />
    );
  }
  const def = wf.data;
  if (!def) {
    return (
      <EmptyState
        icon={<Workflow />}
        title={`No workflow named ${name}`}
        action={
          <Button asChild variant="outline">
            <Link to="/workflows">Back to workflows</Link>
          </Button>
        }
      />
    );
  }
  const canRun =
    allowed("POST", `/api/workflows/${encodeURIComponent(name)}/execute`) && !def.archived;

  return (
    <div className="space-y-5">
      <Link
        to="/workflows/$workflowName"
        params={{ workflowName: name }}
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> {name}
      </Link>
      <PageHeader
        eyebrow="Run"
        title={<span className="font-mono">{name}</span>}
        description={
          def.is_deployed
            ? `Published runs go to ${PROVIDER.workflows}.`
            : `This workflow is not published, so it runs on the local engine. Publish it to run on ${PROVIDER.workflows}.`
        }
        actions={
          execution ? (
            <Button variant="outline" onClick={() => void navigate({ search: {} })}>
              <RotateCcw /> New run
            </Button>
          ) : null
        }
      />
      <WorkflowPrerequisites name={name} />

      {!execution ? (
        <div className="max-w-3xl rounded-xl border border-border bg-card/60 p-4">
          {def.archived ? (
            <p className="text-sm text-muted-foreground">
              This workflow is archived. Restore it to run it.
            </p>
          ) : (
            <WorkflowRunForm
              definition={def}
              onSubmit={(payload) => run.mutate(payload)}
              submitting={run.isPending}
              disabled={!canRun}
              submitLabel="Run workflow"
              footer={
                !canRun ? (
                  <p className="text-xs text-muted-foreground">
                    Your role cannot run this workflow.
                  </p>
                ) : null
              }
            />
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <LiveRunPanel
            executionId={execution}
            detail={stream.detail}
            definition={def}
            workflowName={name}
            live={stream.live}
          />
          {stream.error && stream.done && (
            <p className="rounded-lg border border-red-500/30 bg-red-500/5 px-3 py-2 text-sm text-red-300">
              {stream.error}
            </p>
          )}
          {stream.done && stream.result !== undefined && (
            <div className="rounded-xl border border-border bg-card/60 p-4">
              <ExecutionResult result={stream.result} executionId={execution} />
            </div>
          )}
          {stream.detail && (
            <ExecutionMonitor detail={stream.detail} definition={def} logs={stream.logs} />
          )}
          {!stream.detail && (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Connecting to the run…
            </p>
          )}
          {stream.done && canRun && (
            <Button variant="outline" onClick={() => void navigate({ search: {} })}>
              <Play /> Run again
            </Button>
          )}
        </div>
      )}

      <HumanReviewDialog
        review={review}
        open={!!review}
        onOpenChange={(o) => {
          if (o) return;
          setReview(null);
          if (reviewParam) void navigate({ search: execution ? { execution } : {}, replace: true });
        }}
        onDecided={() => {
          void qc.invalidateQueries({ queryKey: ["reviews"] });
          stream.refresh();
        }}
      />
    </div>
  );
}
