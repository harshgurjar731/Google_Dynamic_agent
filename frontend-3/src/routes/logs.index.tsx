/**
 * `/logs`: the Logs page — Actions (API action traces), Workflows (runs grouped by workflow) and
 * Rules (rule verdicts), all read from Cloud Trace. Run counts are read for every workflow group,
 * but a group's table only once it is opened.
 */
import { useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Loader2,
  RefreshCw,
  ScrollText,
  Workflow,
} from "lucide-react";

import { observabilityApi, type TraceRow } from "@/api/observability";
import {
  formatDuration,
  KindPill,
  nsToDate,
  TIME_RANGES,
  TRACE_KINDS,
  VerdictPill,
} from "@/components/observability/logMeta";
import { PageHeader } from "@/components/shared/PageHeader";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PROVIDER } from "@/lib/provider";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/logs/")({
  head: () => ({ meta: [{ title: "Logs — Agentic AI Design Patterns" }] }),
  component: LogsPage,
});

const ALL = "__all__";
const PAGE = 50;

function whenOf(ns: number | null | undefined): string {
  const d = nsToDate(ns);
  return d ? formatRelative(d.toISOString()) : "—";
}

function useTraces(
  params: { kind?: string; workflow?: string; status?: string; q?: string; hours: number },
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: ["observability", "traces", params],
    queryFn: ({ pageParam }) =>
      observabilityApi.traces({
        ...params,
        page_size: PAGE,
        ...(pageParam ? { cursor: pageParam } : {}),
      }),
    initialPageParam: "" as string,
    getNextPageParam: (last) => (last.has_more && last.cursor ? last.cursor : undefined),
    enabled,
  });
}

function CouldNotRead({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <ErrorState
      title={`Could not read traces from ${PROVIDER.observability}`}
      error={error}
      onRetry={onRetry}
    />
  );
}

function TraceTable({ rows, showWorkflow = true }: { rows: TraceRow[]; showWorkflow?: boolean }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-sm">
        <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
          <tr>
            <th className="px-3 py-2 font-medium">Action</th>
            <th className="px-3 py-2 font-medium">Kind</th>
            {showWorkflow && <th className="px-3 py-2 font-medium">Workflow</th>}
            <th className="px-3 py-2 font-medium">User</th>
            <th className="px-3 py-2 text-right font-medium">Duration</th>
            <th className="px-3 py-2 text-right font-medium">When</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.trace_id} className="border-t border-border/60 hover:bg-muted/30">
              <td className="max-w-[28rem] px-3 py-1.5">
                <Link
                  to="/logs/$traceId"
                  params={{ traceId: t.trace_id }}
                  className={cn(
                    "flex items-center gap-1.5 truncate hover:text-primary",
                    t.error && "text-red-300",
                  )}
                >
                  {t.error && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-red-400" />}
                  <span className="truncate">{t.name}</span>
                </Link>
              </td>
              <td className="px-3 py-1.5">
                <KindPill kind={t.kind} />
              </td>
              {showWorkflow && (
                <td className="px-3 py-1.5 text-xs text-muted-foreground">
                  {t.workflow_name ?? "—"}
                </td>
              )}
              <td className="px-3 py-1.5 text-xs text-muted-foreground">{t.user ?? "—"}</td>
              <td className="px-3 py-1.5 text-right text-xs tabular-nums">
                {formatDuration(t.duration_ms)}
              </td>
              <td className="px-3 py-1.5 text-right text-xs text-muted-foreground">
                {whenOf(t.start_time_ns)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MoreButton({
  q,
}: {
  q: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => unknown };
}) {
  if (!q.hasNextPage) return null;
  return (
    <div className="flex justify-center">
      <Button
        size="sm"
        variant="outline"
        disabled={q.isFetchingNextPage}
        onClick={() => void q.fetchNextPage()}
      >
        {q.isFetchingNextPage && <Loader2 className="animate-spin" />} Load more
      </Button>
    </div>
  );
}

function RangeSelect({ hours, onChange }: { hours: number; onChange: (h: number) => void }) {
  return (
    <Select value={String(hours)} onValueChange={(v) => onChange(Number(v))}>
      <SelectTrigger className="h-8 w-40 text-xs">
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
  );
}

function ActionsTab({ hours }: { hours: number }) {
  const [kind, setKind] = useState(ALL);
  const [status, setStatus] = useState(ALL);
  const [text, setText] = useState("");
  const [search, setSearch] = useState("");
  // The backend filters failures only; "succeeded" is the complement, applied here.
  const q = useTraces({
    hours,
    ...(kind !== ALL ? { kind } : {}),
    ...(status === "error" ? { status } : {}),
    ...(search ? { q: search } : {}),
  });
  const rows = (q.data?.pages.flatMap((p) => p.items) ?? []).filter(
    (t) => status !== "ok" || !t.error,
  );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Select value={kind} onValueChange={setKind}>
          <SelectTrigger className="h-8 w-36 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Every kind</SelectItem>
            {TRACE_KINDS.map((k) => (
              <SelectItem key={k} value={k}>
                {k}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger className="h-8 w-36 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Any outcome</SelectItem>
            <SelectItem value="ok">Succeeded</SelectItem>
            <SelectItem value="error">Failed</SelectItem>
          </SelectContent>
        </Select>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setSearch(text.trim());
          }}
        >
          <Input
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Search actions"
            className="h-8 w-56"
          />
        </form>
      </div>
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : q.error ? (
        <CouldNotRead error={q.error} onRetry={() => void q.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<ScrollText />}
          title="No actions in this range"
          description={`Each action is traced to ${PROVIDER.observability} and shows here a few seconds after it ends.`}
        />
      ) : (
        <>
          <TraceTable rows={rows} />
          <MoreButton q={q} />
        </>
      )}
    </div>
  );
}

function WorkflowGroup({ name, hours }: { name: string; hours: number }) {
  const [open, setOpen] = useState(false);
  // The count is read for every group; the table only once the group is opened.
  const count = useQuery({
    queryKey: ["observability", "workflow-count", name, hours],
    queryFn: () =>
      observabilityApi.traces({ kind: "workflow", workflow: name, hours, page_size: 100 }),
    select: (p) => ({
      n: p.items.length,
      more: p.has_more,
      failed: p.items.filter((t) => t.error).length,
    }),
  });
  const runs = useTraces({ kind: "workflow", workflow: name, hours }, open);
  const rows = runs.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <li className="rounded-lg border border-border">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm"
      >
        {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        <Workflow className="h-4 w-4 text-muted-foreground" />
        <span className="font-medium">{name}</span>
        <span className="ml-auto text-xs text-muted-foreground tabular-nums">
          {count.data
            ? `${count.data.n}${count.data.more ? "+" : ""} run${count.data.n === 1 ? "" : "s"}`
            : "…"}
          {count.data?.failed ? (
            <span className="ml-2 text-red-300">{count.data.failed} failed</span>
          ) : null}
        </span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-border p-3">
          {runs.isLoading ? (
            <Skeleton className="h-24" />
          ) : runs.error ? (
            <CouldNotRead error={runs.error} onRetry={() => void runs.refetch()} />
          ) : rows.length === 0 ? (
            <p className="text-xs text-muted-foreground">No runs in this range.</p>
          ) : (
            <>
              <TraceTable rows={rows} showWorkflow={false} />
              <MoreButton q={runs} />
            </>
          )}
        </div>
      )}
    </li>
  );
}

function WorkflowsTab({ hours }: { hours: number }) {
  const q = useQuery({
    queryKey: ["observability", "workflows", hours],
    queryFn: () => observabilityApi.workflows(hours),
  });
  if (q.isLoading) return <Skeleton className="h-48" />;
  if (q.error) return <CouldNotRead error={q.error} onRetry={() => void q.refetch()} />;
  const list = q.data ?? [];
  if (!list.length)
    return (
      <EmptyState
        icon={<Workflow />}
        title="No workflow runs in this range"
        description={`Each run is traced to ${PROVIDER.observability} as it executes.`}
      />
    );
  return (
    <ul className="space-y-2">
      {list.map((w) => (
        <WorkflowGroup key={w} name={w} hours={hours} />
      ))}
    </ul>
  );
}

function RulesTab({ hours }: { hours: number }) {
  const [verdict, setVerdict] = useState(ALL);
  const q = useInfiniteQuery({
    queryKey: ["observability", "rules", hours, verdict],
    queryFn: ({ pageParam }) =>
      observabilityApi.rules({
        hours,
        page_size: PAGE,
        ...(verdict !== ALL ? { verdict } : {}),
        ...(pageParam ? { cursor: pageParam } : {}),
      }),
    initialPageParam: "" as string,
    getNextPageParam: (last) => (last.has_more && last.cursor ? last.cursor : undefined),
  });
  const rows = q.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <div className="space-y-3">
      <Select value={verdict} onValueChange={setVerdict}>
        <SelectTrigger className="h-8 w-40 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>Every verdict</SelectItem>
          <SelectItem value="fail">Failed</SelectItem>
          <SelectItem value="warn">Warned</SelectItem>
          <SelectItem value="fixed">Fixed</SelectItem>
          <SelectItem value="pass">Passed</SelectItem>
        </SelectContent>
      </Select>
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : q.error ? (
        <CouldNotRead error={q.error} onRetry={() => void q.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState icon={<ScrollText />} title="No rule verdicts in this range" />
      ) : (
        <>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {rows.map((r, i) => (
              <li
                key={`${r.span_id}:${i}`}
                className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm"
              >
                <VerdictPill verdict={r.verdict} />
                <span className="font-medium">{r.rule ?? "rule"}</span>
                {r.workflow_name && (
                  <span className="text-xs text-muted-foreground">in {r.workflow_name}</span>
                )}
                {r.reason && (
                  <span className="w-full truncate text-xs text-muted-foreground sm:w-auto sm:flex-1">
                    {r.reason}
                  </span>
                )}
                <span className="ml-auto text-xs text-muted-foreground">
                  {whenOf(r.start_time_ns)}
                </span>
                {r.trace_id && (
                  <Link
                    to="/logs/$traceId"
                    params={{ traceId: r.trace_id }}
                    className="text-xs text-primary hover:underline"
                  >
                    Trace
                  </Link>
                )}
              </li>
            ))}
          </ul>
          <MoreButton q={q} />
        </>
      )}
    </div>
  );
}

function RefreshButton() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        await qc.invalidateQueries({ queryKey: ["observability"] });
        setBusy(false);
      }}
    >
      <RefreshCw className={cn(busy && "animate-spin")} /> Refresh
    </Button>
  );
}

function LogsPage() {
  const status = useQuery({
    queryKey: ["observability", "status"],
    queryFn: observabilityApi.status,
    staleTime: 60_000,
  });
  const [hours, setHours] = useState(24);
  const consoleUrl = status.data?.console_url;
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Govern"
        title="Logs"
        description={`Every API action, workflow run and rule verdict, traced in ${PROVIDER.observability}.`}
        actions={
          <div className="flex gap-2">
            {consoleUrl && (
              <Button asChild size="sm" variant="outline">
                <a href={consoleUrl} target="_blank" rel="noreferrer">
                  <ExternalLink /> {PROVIDER.console}
                </a>
              </Button>
            )}
            <RefreshButton />
          </div>
        }
      />
      {status.isLoading ? (
        <Skeleton className="h-64" />
      ) : status.error ? (
        <CouldNotRead error={status.error} onRetry={() => void status.refetch()} />
      ) : !status.data?.enabled ? (
        <EmptyState
          icon={<ScrollText />}
          title="Tracing is turned off"
          description={
            status.data?.reason
              ? `Nothing is traced to ${PROVIDER.observability}. ${status.data.reason} Fix it in the backend environment and restart the backend.`
              : `Nothing is traced to ${PROVIDER.observability} yet. To turn it on, set OBSERVABILITY_ENABLED=true and GOOGLE_CLOUD_PROJECT in the backend environment and restart it.`
          }
        />
      ) : (
        <Tabs defaultValue="actions">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <TabsList>
              <TabsTrigger value="actions">Actions</TabsTrigger>
              <TabsTrigger value="workflows">Workflows</TabsTrigger>
              <TabsTrigger value="rules">Rules</TabsTrigger>
            </TabsList>
            <RangeSelect hours={hours} onChange={setHours} />
          </div>
          <TabsContent value="actions" className="mt-4">
            <ActionsTab hours={hours} />
          </TabsContent>
          <TabsContent value="workflows" className="mt-4">
            <WorkflowsTab hours={hours} />
          </TabsContent>
          <TabsContent value="rules" className="mt-4">
            <RulesTab hours={hours} />
          </TabsContent>
        </Tabs>
      )}
    </div>
  );
}
