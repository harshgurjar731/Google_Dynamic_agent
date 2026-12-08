/**
 * A trace page shared by user and admin routes. A trace reaches Cloud Trace a few seconds after its
 * action ends, so a 404 is retried for a while before the trace is shown as missing: "View trace"
 * straight after a run lands on the trace rather than an error.
 */
import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Loader2 } from "lucide-react";

import type { TraceDetail } from "@/api/observability";
import { errorMessage } from "@/api/client";
import { PROVIDER } from "@/lib/provider";

import { TraceView } from "./TraceView";

const RETRY_FOR_MS = 60_000;
const RETRY_EVERY_MS = 3_000;

function status(e: unknown): number | undefined {
  return (e as { response?: { status?: number } } | null)?.response?.status;
}

export interface Crumb {
  label: string;
  to?: string | undefined;
  params?: Record<string, string> | undefined;
}

export function TraceDetailPage({
  queryKey,
  load,
  crumbs,
  executionId,
}: {
  queryKey: unknown[];
  load: () => Promise<TraceDetail>;
  crumbs: Crumb[];
  /** For an execution's trace: says what to expect while a dispatched run has no spans yet. */
  executionId?: string | undefined;
}) {
  const q = useQuery({
    queryKey,
    queryFn: load,
    retry: (count, e) => status(e) === 404 && count * RETRY_EVERY_MS < RETRY_FOR_MS,
    retryDelay: RETRY_EVERY_MS,
    refetchInterval: (query) =>
      executionId && query.state.data && !query.state.data.trace.duration_ms ? 5_000 : false,
  });

  return (
    <div className="space-y-4">
      <nav className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
        {crumbs.map((c, i) => (
          <span key={i} className="flex items-center gap-1">
            {i > 0 && <ChevronRight className="h-3 w-3" />}
            {c.to ? (
              <Link to={c.to as never} params={c.params as never} className="hover:text-foreground">
                {c.label}
              </Link>
            ) : (
              <span className="text-foreground">{c.label}</span>
            )}
          </span>
        ))}
      </nav>
      {q.isLoading ||
      (q.isError && status(q.error) === 404 && q.failureCount * RETRY_EVERY_MS < RETRY_FOR_MS) ? (
        <div className="flex items-center gap-2 rounded-lg border border-border p-6 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          {q.failureCount > 0
            ? executionId
              ? `The run was dispatched to ${PROVIDER.workflows} — steps appear as the worker runs them. Waiting for its trace…`
              : `Waiting for the trace to reach ${PROVIDER.observability}…`
            : "Loading the trace…"}
        </div>
      ) : q.isError ? (
        <div className="rounded-lg border border-border p-6 text-sm">
          {status(q.error) === 404 ? (
            <>
              <p className="font-medium">This trace is not in {PROVIDER.observability} yet</p>
              <p className="mt-1 text-muted-foreground">
                {executionId
                  ? `If the run was dispatched to ${PROVIDER.workflows} — steps appear as the worker runs them. Try again in a moment.`
                  : "Traces arrive a few seconds after the action finishes. Try again in a moment."}
              </p>
            </>
          ) : (
            <p className="text-red-400">{errorMessage(q.error)}</p>
          )}
        </div>
      ) : q.data ? (
        <TraceView detail={q.data} />
      ) : null}
    </div>
  );
}
