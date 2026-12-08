/**
 * `/admin/logs`: what people did across workspaces, read from each workspace's Cloud Trace.
 * Filterable by workspace, person, kind, outcome and text. Sign-in traces never appear: they are
 * private on the backend and recorded in the audit log instead.
 */
import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { AlertTriangle, Loader2 } from "lucide-react";

import { adminApi, type ActivityRow } from "@/api/auth";
import { AdminPage, PageHeader, Panel, useWorkspacesAndRoles } from "@/components/admin/parts";
import {
  formatDuration,
  KindPill,
  nsToDate,
  TIME_RANGES,
  TRACE_KINDS,
} from "@/components/observability/logMeta";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { PROVIDER } from "@/lib/provider";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/admin/logs")({
  head: () => ({ meta: [{ title: "Activity logs — Admin console" }] }),
  component: ActivityLogsPage,
});

const ALL = "__all__";

export function actorLabel(row: Pick<ActivityRow, "actor" | "actor_ref">): string {
  const a = row.actor;
  if (!a) return row.actor_ref ?? "—";
  if ("ref" in a) return `${a.ref} (deleted)`;
  return a.name || a.email || a.id;
}

export function failed(row: Pick<ActivityRow, "error" | "status" | "http_status">): boolean {
  const http = Number(row.http_status);
  return !!row.error || row.status === "ERROR" || (Number.isFinite(http) && http >= 400);
}

function ActivityLogsPage() {
  const { workspaces } = useWorkspacesAndRoles();
  const users = useQuery({ queryKey: ["admin", "users", {}], queryFn: () => adminApi.users() });
  const [workspace, setWorkspace] = useState(ALL);
  const [user, setUser] = useState(ALL);
  const [kind, setKind] = useState(ALL);
  const [status, setStatus] = useState<typeof ALL | "ok" | "error">(ALL);
  const [hours, setHours] = useState(168);
  const [text, setText] = useState("");
  const [q, setQ] = useState("");

  const params = {
    hours,
    page_size: 50,
    ...(workspace !== ALL ? { workspace_id: workspace } : {}),
    ...(user !== ALL ? { user_id: user } : {}),
    ...(kind !== ALL ? { kind } : {}),
    ...(status !== ALL ? { status } : {}),
    ...(q ? { q } : {}),
  };
  const logs = useInfiniteQuery({
    queryKey: ["admin", "logs", params],
    queryFn: ({ pageParam }) =>
      adminApi.activity(pageParam ? { ...params, cursor: pageParam } : params),
    initialPageParam: "",
    getNextPageParam: (last) => (last.has_more && last.cursor ? last.cursor : undefined),
  });

  const pages = logs.data?.pages ?? [];
  const first = pages[0];
  const rows = pages.flatMap((p) => p.items);
  const errors = pages[pages.length - 1]?.errors ?? [];

  return (
    <AdminPage>
      <PageHeader
        title="Activity logs"
        description={`What people did, read from each workspace's ${PROVIDER.observability}. Traces reach ${PROVIDER.observability} a few seconds after an action ends. Sign-ins are never sent to ${PROVIDER.observability}: see the audit log.`}
      />
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setQ(text.trim());
        }}
      >
        <Select value={workspace} onValueChange={setWorkspace}>
          <SelectTrigger className="h-9 w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All workspaces</SelectItem>
            {workspaces.map((w) => (
              <SelectItem key={w.id} value={w.id}>
                {w.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={user} onValueChange={setUser}>
          <SelectTrigger className="h-9 w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Everyone</SelectItem>
            {(users.data ?? []).map((u) => (
              <SelectItem key={u.id} value={u.id}>
                {u.name || u.email}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={kind} onValueChange={setKind}>
          <SelectTrigger className="h-9 w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All kinds</SelectItem>
            {TRACE_KINDS.map((k) => (
              <SelectItem key={k} value={k}>
                {k}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={status} onValueChange={(v) => setStatus(v as typeof status)}>
          <SelectTrigger className="h-9 w-32">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Any outcome</SelectItem>
            <SelectItem value="ok">Succeeded</SelectItem>
            <SelectItem value="error">Failed</SelectItem>
          </SelectContent>
        </Select>
        <Select value={String(hours)} onValueChange={(v) => setHours(Number(v))}>
          <SelectTrigger className="h-9 w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {TIME_RANGES.map((r) => (
              <SelectItem key={r.hours} value={String(r.hours)}>
                {r.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Input
          className="h-9 w-56"
          placeholder="Search names"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <Button type="submit" variant="outline" size="sm" className="h-9">
          Search
        </Button>
      </form>

      {errors.length > 0 && (
        <div className="space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-300">
          {errors.map((e) => (
            <p key={e.workspace_id} className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>
                <b>{e.workspace_name ?? e.workspace_id}</b>: {e.message}
              </span>
            </p>
          ))}
        </div>
      )}

      {logs.isLoading ? (
        <Skeleton className="h-96" />
      ) : logs.isError && !first ? (
        <ErrorState
          error={logs.error}
          title={`Could not read traces from ${PROVIDER.observability}`}
          onRetry={() => void logs.refetch()}
        />
      ) : first && !first.enabled ? (
        <EmptyState
          title="Tracing is turned off"
          description={`Turn on observability in Settings to record what people do; each action is then traced to ${PROVIDER.observability}.`}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No activity"
          description="Nothing matches these filters in this time range."
        />
      ) : (
        <Panel>
          <ul className="divide-y divide-border">
            {rows.map((r) => (
              <li key={`${r.read_from ?? r.workspace_id}:${r.trace_id}`}>
                <Link
                  to="/admin/logs/$workspaceId/$traceId"
                  params={{ workspaceId: r.read_from ?? r.workspace_id ?? "", traceId: r.trace_id }}
                  className="flex items-center gap-3 py-2 text-sm hover:text-primary"
                >
                  <span
                    className={cn(
                      "h-2 w-2 shrink-0 rounded-full",
                      failed(r) ? "bg-red-400" : "bg-emerald-400",
                    )}
                  />
                  <KindPill kind={r.kind} className="shrink-0" />
                  <span className="min-w-0 flex-1 truncate">
                    <span className="text-muted-foreground">{actorLabel(r)}</span> · {r.name}
                    {r.http_status ? (
                      <span className="ml-1 font-mono text-xs text-muted-foreground">
                        {String(r.http_status)}
                      </span>
                    ) : null}
                  </span>
                  <span className="hidden shrink-0 text-xs text-muted-foreground md:inline">
                    {r.workspace_name}
                  </span>
                  <span className="w-16 shrink-0 text-right text-xs text-muted-foreground tabular-nums">
                    {formatDuration(r.duration_ms)}
                  </span>
                  <span className="w-24 shrink-0 text-right text-xs text-muted-foreground">
                    {formatRelative(nsToDate(r.start_time_ns))}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {logs.hasNextPage && (
            <div className="mt-3 flex justify-center">
              <Button
                variant="outline"
                size="sm"
                disabled={logs.isFetchingNextPage}
                onClick={() => void logs.fetchNextPage()}
              >
                {logs.isFetchingNextPage && <Loader2 className="animate-spin" />} Load more
              </Button>
            </div>
          )}
        </Panel>
      )}
    </AdminPage>
  );
}
