/**
 * The detailed view of one workflow execution, with tabs for Result, Events, Logs, Trace, History
 * and Control (signal, query, update, cancel, terminate, reset). Signal, cancel, terminate and
 * reset are part of running workflows, so they need the run permission, not the manage one.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Copy, Loader2, Send } from "lucide-react";
import { toast } from "sonner";

import { executionsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useAllowed } from "@/lib/policy";
import { PROVIDER } from "@/lib/provider";
import { formatDuration, formatTimestamp } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { ExecutionDetail, LogLine, TraceSpan, WorkflowDefinition } from "@/types";

import { ExecutionResult } from "./result/ExecutionResult";
import { FixStepButton } from "./FixStepButton";
import { buildLiveRun } from "./live/runModel";

export function unwrapResult(r: unknown): unknown {
  if (r && typeof r === "object" && !Array.isArray(r)) {
    const o = r as Record<string, unknown>;
    if (Object.keys(o).length === 1 && "result" in o) return o["result"];
  }
  return r;
}

function JsonNode({ value }: { value: unknown }) {
  return (
    <pre className="custom-scrollbar max-h-[28rem] overflow-auto rounded-lg bg-muted/40 p-3 font-mono text-[11px]">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

function ResultTab({
  detail,
  definition,
}: {
  detail: ExecutionDetail;
  definition: WorkflowDefinition | null | undefined;
}) {
  const run = useMemo(() => buildLiveRun(detail, definition), [detail, definition]);
  if (run.failedStep || detail.error) {
    return (
      <div className="space-y-3">
        <div className="rounded-lg border border-red-500/40 bg-red-500/5 p-3 text-sm text-red-300">
          {run.failedStep ? (
            <>
              Failed at <b>{run.failedStep.id}</b>: {run.failedStep.error ?? run.error}
            </>
          ) : (
            detail.error
          )}
        </div>
        {run.failedStep && (
          <FixStepButton
            definition={definition}
            stepId={run.failedStep.id}
            error={run.failedStep.error}
            input={run.failedStep.reported?.input}
            workflowName={detail.workflow_name}
            executionId={detail.execution_id}
            size="sm"
          />
        )}
        {detail.result !== undefined && detail.result !== null && (
          <ExecutionResult result={unwrapResult(detail.result)} executionId={detail.execution_id} />
        )}
      </div>
    );
  }
  if (detail.result === undefined || detail.result === null)
    return <p className="text-sm text-muted-foreground">No result yet.</p>;
  return <ExecutionResult result={unwrapResult(detail.result)} executionId={detail.execution_id} />;
}

function EventsTab({ id }: { id: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["executions", "history", id],
    queryFn: () => executionsApi.history(id),
  });
  if (isLoading) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;
  if (error) return <p className="text-xs text-red-400">{errorMessage(error)}</p>;
  const events = (data?.["events"] as Array<Record<string, unknown>> | undefined) ?? [];
  if (!events.length) return <JsonNode value={data} />;
  return (
    <ol className="space-y-1 text-xs">
      {events.map((e, i) => (
        <li key={i} className="flex gap-3 rounded-md px-2 py-1 hover:bg-accent/30">
          <span className="w-10 shrink-0 font-mono text-muted-foreground">
            {String(e["event_id"] ?? i + 1)}
          </span>
          <span className="w-44 shrink-0 truncate font-medium">
            {String(e["event_type"] ?? e["type"] ?? "")}
          </span>
          <span className="text-muted-foreground">
            {formatTimestamp(e["event_time"] as string | undefined)}
          </span>
        </li>
      ))}
    </ol>
  );
}

function LogsTab({ id, live }: { id: string; live: LogLine[] }) {
  const { data } = useQuery({
    queryKey: ["executions", "logs", id],
    queryFn: () => executionsApi.logs(id, { limit: 2000 }),
    refetchInterval: 5000,
  });
  const lines = (live.length ? live : (data?.lines ?? data?.logs ?? [])) as LogLine[];
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(
        lines.map((l) => `${l.timestamp} ${l.level} ${l.message}`).join("\n"),
      );
      toast.success("Logs copied to clipboard");
    } catch {
      toast.error("Could not copy");
    }
  };
  return (
    <div className="space-y-2">
      <div className="flex justify-end">
        <Button size="xs" variant="ghost" onClick={() => void copy()} disabled={!lines.length}>
          <Copy /> Copy
        </Button>
      </div>
      <div className="custom-scrollbar max-h-[28rem] overflow-auto rounded-lg bg-muted/40 p-2 font-mono text-[11px]">
        {lines.length ? (
          lines.map((l, i) => (
            <div
              key={i}
              className={cn(
                "whitespace-pre-wrap",
                /error/i.test(l.level) && "text-red-400",
                /warn/i.test(l.level) && "text-amber-400",
              )}
            >
              <span className="text-muted-foreground">{l.timestamp?.slice(11, 23)}</span>{" "}
              {l.step_id ? `[${l.step_id}] ` : ""}
              {l.message}
            </div>
          ))
        ) : (
          <p className="text-muted-foreground">No log lines.</p>
        )}
      </div>
    </div>
  );
}

function flattenSpan(spans: TraceSpan[]): Array<TraceSpan & { depth: number }> {
  const kids = new Map<string | null, TraceSpan[]>();
  for (const s of spans) {
    const k = s.parent_id ?? null;
    kids.set(k, [...(kids.get(k) ?? []), s]);
  }
  const ids = new Set(spans.map((s) => s.span_id));
  const roots = spans.filter((s) => !s.parent_id || !ids.has(s.parent_id));
  const out: Array<TraceSpan & { depth: number }> = [];
  const walk = (s: TraceSpan, depth: number) => {
    out.push({ ...s, depth });
    for (const c of (kids.get(s.span_id) ?? []).sort((a, b) => a.start_ms - b.start_ms))
      walk(c, depth + 1);
  };
  roots.sort((a, b) => a.start_ms - b.start_ms).forEach((r) => walk(r, 0));
  return out;
}

function maxSpanEndNs(spans: TraceSpan[]): number {
  return Math.max(1, ...spans.map((s) => s.end_ms ?? s.start_ms));
}

function spanTone(s: TraceSpan): string {
  const st = String(s.status ?? "").toLowerCase();
  if (st.includes("error") || st.includes("fail")) return "bg-red-400";
  if (/activity/i.test(s.kind ?? s.name)) return "bg-blue-400";
  return "bg-primary/70";
}

function TraceTab({ id }: { id: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["executions", "trace", id],
    queryFn: () => executionsApi.traceSummary(id),
  });
  if (isLoading) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;
  if (error) return <p className="text-xs text-red-400">{errorMessage(error)}</p>;
  const spans = data?.spans ?? [];
  const start = Math.min(...spans.map((s) => s.start_ms), Infinity);
  const end = maxSpanEndNs(spans);
  const total = Math.max(1, end - (Number.isFinite(start) ? start : 0));
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {data?.activities ?? 0} activities · {data?.failures ?? 0} failures · {data?.retries ?? 0}{" "}
        retries · {formatDuration(data?.duration_ms)} — the timing of this run, in{" "}
        {PROVIDER.observability}
      </p>
      <div className="space-y-0.5">
        {flattenSpan(spans).map((s) => {
          const left = ((s.start_ms - start) / total) * 100;
          const width = Math.max(0.5, (((s.end_ms ?? s.start_ms) - s.start_ms) / total) * 100);
          return (
            <div
              key={s.span_id}
              className="grid grid-cols-[14rem_1fr_4rem] items-center gap-2 text-[11px]"
            >
              <span className="truncate" style={{ paddingLeft: s.depth * 10 }} title={s.name}>
                {s.name}
              </span>
              <span className="relative h-2 rounded bg-muted">
                <span
                  className={cn("absolute top-0 h-2 rounded", spanTone(s))}
                  style={{ left: `${left}%`, width: `${width}%` }}
                />
              </span>
              <span className="text-right font-mono text-muted-foreground">
                {formatDuration((s.end_ms ?? s.start_ms) - s.start_ms)}
              </span>
            </div>
          );
        })}
        {!spans.length && <p className="text-xs text-muted-foreground">No spans recorded.</p>}
      </div>
    </div>
  );
}

function HistoryTab({ detail }: { detail: ExecutionDetail }) {
  return (
    <dl className="grid grid-cols-[9rem_1fr] gap-x-3 gap-y-1.5 text-xs">
      <dt className="text-muted-foreground">Run id</dt>
      <dd className="font-mono break-all">{detail.execution_id}</dd>
      {detail.run_id && (
        <>
          <dt className="text-muted-foreground">{PROVIDER.workflows} run</dt>
          <dd className="font-mono break-all">{detail.run_id}</dd>
        </>
      )}
      <dt className="text-muted-foreground">Started</dt>
      <dd>{formatTimestamp(detail.start_time)}</dd>
      <dt className="text-muted-foreground">Closed</dt>
      <dd>{detail.close_time ? formatTimestamp(detail.close_time) : "—"}</dd>
      <dt className="text-muted-foreground">Duration</dt>
      <dd>{formatDuration(detail.duration_ms)}</dd>
      {detail.task_queue && (
        <>
          <dt className="text-muted-foreground">Task queue</dt>
          <dd className="font-mono">{detail.task_queue}</dd>
        </>
      )}
      <dt className="text-muted-foreground">Input</dt>
      <dd>
        <JsonNode value={detail.input} />
      </dd>
    </dl>
  );
}

function ControlTab({ id }: { id: string }) {
  const allowed = useAllowed();
  const base = `/api/workflows/executions/${encodeURIComponent(id)}`;
  const [kind, setKind] = useState<"signal" | "query" | "update">("signal");
  const [handler, setHandler] = useState("");
  const [payload, setPayload] = useState("");
  const [reason, setReason] = useState("");
  const [eventId, setEventId] = useState("");
  const [reply, setReply] = useState<unknown>(undefined);
  const parse = (): unknown => {
    if (!payload.trim()) return undefined;
    try {
      return JSON.parse(payload);
    } catch {
      return payload;
    }
  };
  const send = useMutation({
    mutationFn: () =>
      kind === "signal"
        ? executionsApi.signal(id, handler, parse())
        : kind === "query"
          ? executionsApi.query(id, handler, parse())
          : executionsApi.update(id, handler, parse()),
    onSuccess: (r) => {
      setReply(r);
      toast.success(`Sent ${kind}: ${handler}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const cancel = useMutation({
    mutationFn: () => executionsApi.cancel(id),
    onSuccess: () => toast.success("Cancel requested"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const terminate = useMutation({
    mutationFn: () => executionsApi.terminate(id, reason || undefined),
    onSuccess: () => toast.success("Terminate requested"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reset = useMutation({
    mutationFn: () =>
      executionsApi.reset(id, { event_id: Number(eventId), reason: reason || null }),
    onSuccess: () => toast.success("Reset requested"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const canSignal = allowed("POST", `${base}/signals`);
  return (
    <div className="space-y-5">
      {canSignal && (
        <section className="space-y-2">
          <div className="flex gap-1">
            {(["signal", "query", "update"] as const).map((k) => (
              <Button
                key={k}
                size="xs"
                variant={kind === k ? "secondary" : "ghost"}
                onClick={() => setKind(k)}
                className="capitalize"
              >
                {k}
              </Button>
            ))}
          </div>
          <div className="grid gap-2 sm:grid-cols-[12rem_1fr]">
            <Input
              value={handler}
              onChange={(e) => setHandler(e.target.value)}
              placeholder={kind === "signal" ? "user_message" : "handler name"}
              className="h-8 text-sm"
            />
            <Textarea
              value={payload}
              onChange={(e) => setPayload(e.target.value)}
              placeholder="Payload (JSON or text)"
              rows={2}
            />
          </div>
          <Button
            size="sm"
            onClick={() => send.mutate()}
            disabled={send.isPending || (!handler && kind !== "signal")}
          >
            {send.isPending ? <Loader2 className="animate-spin" /> : <Send />} Send {kind}
          </Button>
          {reply !== undefined && <JsonNode value={reply} />}
        </section>
      )}
      <section className="space-y-2">
        <Label className="text-xs">Reason (for terminate and reset)</Label>
        <Input value={reason} onChange={(e) => setReason(e.target.value)} className="h-8 text-sm" />
        <div className="flex flex-wrap gap-2">
          {allowed("POST", `${base}/cancel`) && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => cancel.mutate()}
              disabled={cancel.isPending}
            >
              Cancel
            </Button>
          )}
          {allowed("POST", `${base}/terminate`) && (
            <Button
              size="sm"
              variant="destructive"
              onClick={() => terminate.mutate()}
              disabled={terminate.isPending}
            >
              Terminate
            </Button>
          )}
        </div>
        {allowed("POST", `${base}/reset`) && (
          <div className="flex items-center gap-2">
            <Input
              value={eventId}
              onChange={(e) => setEventId(e.target.value.replace(/\D/g, ""))}
              placeholder="Event id"
              className="h-8 w-28 text-sm"
            />
            <Button
              size="sm"
              variant="outline"
              onClick={() => reset.mutate()}
              disabled={!eventId || reset.isPending}
            >
              Reset to event
            </Button>
          </div>
        )}
      </section>
    </div>
  );
}

export function ExecutionMonitor({
  detail,
  definition,
  logs = [],
  className,
}: {
  detail: ExecutionDetail;
  definition?: WorkflowDefinition | null | undefined;
  logs?: LogLine[];
  className?: string | undefined;
}) {
  return (
    <Tabs
      defaultValue="result"
      className={cn("rounded-xl border border-border bg-card p-4", className)}
    >
      <TabsList>
        <TabsTrigger value="result">Result</TabsTrigger>
        <TabsTrigger value="events">Events</TabsTrigger>
        <TabsTrigger value="logs">Logs</TabsTrigger>
        <TabsTrigger value="trace">Trace</TabsTrigger>
        <TabsTrigger value="history">Details</TabsTrigger>
        <TabsTrigger value="control">Control</TabsTrigger>
      </TabsList>
      <TabsContent value="result" className="pt-3">
        <ResultTab detail={detail} definition={definition} />
      </TabsContent>
      <TabsContent value="events" className="pt-3">
        <EventsTab id={detail.execution_id} />
      </TabsContent>
      <TabsContent value="logs" className="pt-3">
        <LogsTab id={detail.execution_id} live={logs} />
      </TabsContent>
      <TabsContent value="trace" className="pt-3">
        <TraceTab id={detail.execution_id} />
      </TabsContent>
      <TabsContent value="history" className="pt-3">
        <HistoryTab detail={detail} />
      </TabsContent>
      <TabsContent value="control" className="pt-3">
        <ControlTab id={detail.execution_id} />
      </TabsContent>
    </Tabs>
  );
}
