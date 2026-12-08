/**
 * `/admin/health`: system health with details per component (API, database, AI models, Tool
 * Service, graph, workflow engine, workers per workspace). An optional component that is down is a
 * notice, not degradation (the backend's verdict rules).
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  Loader2,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { adminApi, type HealthComponent } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AdminPage,
  KeyStatusBadge,
  PageHeader,
  Panel,
  WorkerBadge,
} from "@/components/admin/parts";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useUiConfig } from "@/lib/uiConfig";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/admin/health")({
  head: () => ({ meta: [{ title: "System health — Admin console" }] }),
  component: AdminHealthPage,
});

const STATE_ORDER: Record<string, number> = { down: 0, degraded: 1, notice: 2, off: 3, ok: 4 };
const SEVERITY_ORDER: Record<string, number> = { critical: 0, major: 1, minor: 2 };

/** Worst first: by state, then by how much the component matters. */
export function rank(c: HealthComponent): number {
  return (STATE_ORDER[c.state] ?? 2) * 10 + (SEVERITY_ORDER[c.severity] ?? 3);
}

export function formatDetail(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.map((v) => formatDetail(v)).join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function uptime(seconds: number | null | undefined): string {
  if (!seconds || seconds < 0) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

const STATE_META: Record<string, { icon: typeof CheckCircle2; tone: string; label: string }> = {
  ok: { icon: CheckCircle2, tone: "text-emerald-400", label: "OK" },
  degraded: { icon: AlertTriangle, tone: "text-amber-400", label: "Degraded" },
  down: { icon: XCircle, tone: "text-red-400", label: "Down" },
  notice: { icon: AlertTriangle, tone: "text-sky-400", label: "Notice" },
  off: { icon: CircleDashed, tone: "text-muted-foreground", label: "Off" },
};

const HEADLINE_TONE: Record<string, string> = {
  operational: "border-emerald-500/30 bg-emerald-500/5 text-emerald-300",
  degraded: "border-amber-500/30 bg-amber-500/5 text-amber-300",
  outage: "border-red-500/30 bg-red-500/5 text-red-300",
};

export function ComponentCard({ c }: { c: HealthComponent }) {
  const meta = STATE_META[c.state] ?? STATE_META["notice"]!;
  const Icon = meta.icon;
  const details = Object.entries(c.details ?? {});
  return (
    <div
      className={cn(
        "rounded-xl border bg-card p-4",
        c.state === "down"
          ? "border-red-500/40"
          : c.state === "degraded"
            ? "border-amber-500/40"
            : "border-border",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Icon className={cn("h-4 w-4 shrink-0", meta.tone)} />
          <p className="truncate text-sm font-semibold">{c.name}</p>
        </div>
        <span className="shrink-0 text-[10px] text-muted-foreground uppercase">
          {meta.label} · {c.severity}
          {c.latency_ms != null ? ` · ${c.latency_ms} ms` : ""}
        </span>
      </div>
      <p className="mt-2 text-xs break-words text-muted-foreground">{c.message}</p>
      {c.impact && <p className="mt-1 text-xs text-amber-300">{c.impact}</p>}
      {details.length > 0 && (
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11px]">
          {details.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k.replace(/_/g, " ")}</dt>
              <dd className="truncate font-mono" title={formatDetail(v)}>
                {formatDetail(v)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function AdminHealthPage() {
  const qc = useQueryClient();
  const ui = useUiConfig();
  const poll = Math.max(5, Number(ui.UI_HEALTH_PAGE_POLL_SECONDS) || 15) * 1000;
  const q = useQuery({
    queryKey: ["admin", "health"],
    queryFn: () => adminApi.health(),
    refetchInterval: poll,
  });
  const [refreshing, setRefreshing] = useState(false);

  const refresh = async () => {
    setRefreshing(true);
    try {
      qc.setQueryData(["admin", "health"], await adminApi.health(true));
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setRefreshing(false);
    }
  };

  const data = q.data;
  const components = [...(data?.components ?? [])].sort((a, b) => rank(a) - rank(b));
  const upSeconds = Number(
    data?.components.find((c) => c.key === "api")?.details["uptime_seconds"] ??
      data?.uptime_seconds ??
      0,
  );
  return (
    <AdminPage>
      <PageHeader
        title="System health"
        description="Every part of the platform, worst first."
        actions={
          <Button variant="outline" disabled={refreshing} onClick={() => void refresh()}>
            {refreshing ? <Loader2 className="animate-spin" /> : <RefreshCw />} Check now
          </Button>
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : !data ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : (
        <>
          <div
            className={cn(
              "flex flex-wrap items-center justify-between gap-2 rounded-xl border px-4 py-3",
              HEADLINE_TONE[data.status],
            )}
          >
            <p className="font-medium">{data.headline}</p>
            <p className="text-xs text-muted-foreground">
              Version {data.version}
              {upSeconds ? ` · up ${uptime(upSeconds)}` : ""} · checked{" "}
              {new Date(data.checked_at * 1000).toLocaleTimeString()}
            </p>
          </div>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {components.map((c) => (
              <ComponentCard key={c.key} c={c} />
            ))}
          </div>
          <Panel
            title="Workspaces"
            description="Each workspace's Google credentials, as Google last answered, and its workflow worker."
          >
            {data.workspaces.length === 0 ? (
              <p className="text-sm text-muted-foreground">No workspaces.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border text-left text-[11px] text-muted-foreground uppercase">
                      <th className="py-1.5 pr-3 font-medium">Workspace</th>
                      <th className="py-1.5 pr-3 font-medium">Credentials</th>
                      <th className="py-1.5 pr-3 font-medium">Worker</th>
                      <th className="py-1.5 pr-3 font-medium">Published</th>
                      <th className="py-1.5 pr-3 font-medium">Restarts</th>
                      <th className="py-1.5 font-medium">Last error</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.workspaces.map((w) => (
                      <tr
                        key={w.id}
                        className={cn(
                          "border-b border-border/50 align-top",
                          w.disabled && "opacity-50",
                        )}
                      >
                        <td className="py-2 pr-3">
                          <Link
                            to="/admin/workspaces/$id"
                            params={{ id: w.id }}
                            className="hover:underline"
                          >
                            {w.name}
                          </Link>
                          {w.disabled && (
                            <span className="ml-1 text-xs text-muted-foreground">(disabled)</span>
                          )}
                        </td>
                        <td className="py-2 pr-3">
                          <KeyStatusBadge status={w.key_status} title={w.key_error ?? undefined} />
                        </td>
                        <td className="py-2 pr-3">
                          <WorkerBadge state={w.worker_stale ? "unknown" : w.worker_state} />
                        </td>
                        <td className="py-2 pr-3 tabular-nums">{w.published_workflows}</td>
                        <td className="py-2 pr-3 tabular-nums">{w.restarts}</td>
                        <td className="max-w-xs py-2 text-xs break-words text-muted-foreground">
                          {w.last_error ?? w.key_error ?? "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      )}
    </AdminPage>
  );
}
