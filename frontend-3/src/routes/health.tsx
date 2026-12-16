/**
 * `/health`: the user-facing system status — an overall verdict, what is affected, and each
 * component in plain language. `/health` is also the backend's health API; the dev proxy serves
 * this page to HTML requests.
 */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { AlertTriangle, CheckCircle2, CircleDashed, RefreshCw, XCircle } from "lucide-react";

import { statusApi } from "@/api/auth";
import { SYSTEM_STATUS_IDENTITY, type SystemStatus } from "@/components/layout/HealthIndicator";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/StatusPill";
import { useCurrentUser } from "@/lib/auth";
import { useUiConfig } from "@/lib/uiConfig";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/health")({
  head: () => ({ meta: [{ title: "System status — Agentic AI Design Patterns" }] }),
  component: StatusPage,
});

type Row = NonNullable<SystemStatus["components"]>[number];

const STATE: Record<string, { icon: typeof CheckCircle2; tone: string; label: string }> = {
  ok: { icon: CheckCircle2, tone: "text-emerald-400", label: "Working" },
  degraded: { icon: AlertTriangle, tone: "text-amber-400", label: "Degraded" },
  down: { icon: XCircle, tone: "text-red-400", label: "Not working" },
  off: { icon: CircleDashed, tone: "text-muted-foreground", label: "Turned off" },
};

const VERDICT_TONE: Record<string, { box: string; icon: typeof CheckCircle2; sub: string }> = {
  operational: {
    box: "border-emerald-500/30 bg-emerald-500/10 text-emerald-400",
    icon: CheckCircle2,
    sub: "Everything is working normally.",
  },
  degraded: {
    box: "border-amber-500/30 bg-amber-500/10 text-amber-400",
    icon: AlertTriangle,
    sub: "The platform is live, but some features are affected. Details below.",
  },
  outage: {
    box: "border-red-500/30 bg-red-500/10 text-red-400",
    icon: XCircle,
    sub: "The platform can't do its main work right now. Your administrator has the details.",
  },
};

function Verdict({ status }: { status: SystemStatus }) {
  const identity = SYSTEM_STATUS_IDENTITY[status.status] ?? SYSTEM_STATUS_IDENTITY["unknown"]!;
  const tone = VERDICT_TONE[status.status] ?? VERDICT_TONE["degraded"]!;
  const Icon = tone.icon;
  const headline =
    status.status === "operational"
      ? "Live — all systems operational"
      : (status.headline ?? identity.label);
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-3 rounded-xl border p-5",
        tone.box,
      )}
    >
      <div className="flex min-w-0 items-start gap-3">
        <Icon className="mt-0.5 h-6 w-6 shrink-0" />
        <div className="min-w-0">
          <p className="text-lg font-semibold">{headline}</p>
          <p className="mt-0.5 text-sm text-foreground/80">{tone.sub}</p>
          {status.checked_at && (
            <p className="mt-2 text-xs text-muted-foreground">
              Last checked {new Date(status.checked_at * 1000).toLocaleTimeString()}
            </p>
          )}
        </div>
      </div>
      <StatusPill identity={identity} />
    </div>
  );
}

function IssueRow({ row }: { row: Row }) {
  const s = STATE[row.state] ?? STATE["degraded"]!;
  const Icon = s.icon;
  return (
    <li className="flex items-start gap-3 py-2.5">
      <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", s.tone)} />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">
          {row.name} <span className={cn("ml-1 text-xs font-normal", s.tone)}>{s.label}</span>
        </p>
        {row.message && <p className="mt-0.5 text-xs text-muted-foreground">{row.message}</p>}
        {row.impact && <p className="mt-0.5 text-xs text-amber-300">{row.impact}</p>}
      </div>
    </li>
  );
}

function StatusPage() {
  const ui = useUiConfig();
  const user = useCurrentUser();
  const seconds = Math.max(5, Number(ui.UI_HEALTH_PAGE_POLL_SECONDS) || 15);
  const q = useQuery({
    queryKey: ["status", user?.workspace?.id ?? ""],
    queryFn: () => statusApi.get() as Promise<SystemStatus>,
    refetchInterval: seconds * 1000,
    retry: 0,
  });
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <PageHeader
        eyebrow="Status"
        title="System status"
        description={`${user?.workspace?.name ? `For your work in ${user.workspace.name}. ` : ""}Checked automatically every ${seconds} seconds.`}
        actions={
          <Button variant="outline" disabled={q.isFetching} onClick={() => void q.refetch()}>
            <RefreshCw className={cn(q.isFetching && "animate-spin")} /> Check now
          </Button>
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : !q.data ? (
        <ErrorState
          error={q.error}
          title="The platform is not answering"
          onRetry={() => void q.refetch()}
        />
      ) : (
        <>
          <Verdict status={q.data} />
          {!!q.data.issues?.length && (
            <section className="rounded-xl border border-border bg-card px-5 py-3">
              <h2 className="text-sm font-semibold">What's affected</h2>
              <ul className="divide-y divide-border">
                {q.data.issues.map((r) => (
                  <IssueRow key={r.key} row={r} />
                ))}
              </ul>
            </section>
          )}
          <section className="rounded-xl border border-border bg-card px-5 py-3">
            <h2 className="text-sm font-semibold">Components</h2>
            <ul className="divide-y divide-border">
              {(q.data.components ?? []).map((r) => (
                <IssueRow key={r.key} row={r} />
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
