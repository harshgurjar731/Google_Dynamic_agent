/**
 * `/health`: the user-facing system status — an overall verdict, what is affected, and each
 * component in plain language. `/health` is also the backend's health API; the dev proxy serves
 * this page to HTML requests.
 */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { AlertTriangle, CheckCircle2, CircleDashed, XCircle } from "lucide-react";

import { statusApi } from "@/api/auth";
import { SYSTEM_STATUS_IDENTITY, type SystemStatus } from "@/components/layout/HealthIndicator";
import { PageHeader } from "@/components/shared/PageHeader";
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

function Verdict({ status }: { status: SystemStatus }) {
  const identity = SYSTEM_STATUS_IDENTITY[status.status] ?? SYSTEM_STATUS_IDENTITY["unknown"]!;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-card p-5">
      <div>
        <p className="font-display text-xl font-bold">{status.headline ?? identity.label}</p>
        {status.checked_at && (
          <p className="mt-1 text-xs text-muted-foreground">
            Checked {new Date(status.checked_at * 1000).toLocaleTimeString()}
          </p>
        )}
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
        description="Whether every part of the platform is working for you right now."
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
