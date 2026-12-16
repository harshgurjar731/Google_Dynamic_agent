/**
 * The planning report for one run: start and end, time per layer, each question asked and how
 * long it waited, model and tool calls, rewinds and errors.
 */
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";

import { QK } from "@/api/queryKeys";
import { runsApi } from "@/api/runs";
import { ErrorState } from "@/components/ui/ErrorState";
import { formatDuration, formatTimestamp } from "@/lib/status";
import { cn } from "@/lib/utils";

interface LayerRow {
  name: string;
  label?: string;
  kind?: string;
  state?: string;
  ms?: number | null;
  runs?: number;
  summary?: string;
  error?: string | null;
  group?: string;
}

interface Report {
  run: { status: string; title?: string };
  timed: boolean;
  started_at: number | null;
  finished_at: number | null;
  duration_ms: number | null;
  waiting_ms: number | null;
  working_ms: number | null;
  layers: LayerRow[];
  layer_counts: Record<string, number>;
  decisions: Array<{
    id: string;
    kind?: string;
    title?: string;
    choice?: string | null;
    by?: string | null;
    waited_ms?: number | null;
    extended?: number;
  }>;
  rewinds: Array<{ round?: number; to?: string; from?: string; reason?: string }>;
  calls: Array<{ kind: string; count: number }>;
  models: Array<{ model: string; count: number }>;
  errors: Array<{ layer?: string; message?: string; error?: string } | string>;
}

function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="rounded-lg border border-border bg-muted/20 p-3">
      <p className="eyebrow">{label}</p>
      <p className="mt-1 font-mono text-sm tabular-nums">{value}</p>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h4 className="eyebrow">{title}</h4>
      {children}
    </section>
  );
}

function ChartRow({ row, max }: { row: LayerRow; max: number }) {
  const ms = row.ms ?? 0;
  const pct = max ? Math.max(1, (ms / max) * 100) : 0;
  const tone =
    row.state === "failed"
      ? "bg-red"
      : row.state === "skipped"
        ? "bg-muted-foreground/40"
        : "bg-primary";
  return (
    <div className="grid grid-cols-[10rem_1fr_4rem] items-center gap-2 text-xs">
      <span className="truncate" title={row.name}>
        {row.label || row.name}
      </span>
      <div className="h-2 overflow-hidden rounded-full bg-muted">
        <div className={cn("h-full rounded-full", tone)} style={{ width: `${pct}%` }} />
      </div>
      <span className="text-right font-mono tabular-nums text-muted-foreground">
        {row.ms != null ? formatDuration(row.ms) : "—"}
      </span>
    </div>
  );
}

function TimeChart({ layers }: { layers: LayerRow[] }) {
  const timed = layers.filter((l) => l.ms != null);
  const max = Math.max(0, ...timed.map((l) => l.ms ?? 0));
  if (!timed.length) return <p className="text-xs text-muted-foreground">No timings recorded.</p>;
  return (
    <div className="space-y-1.5">
      {timed.map((l) => (
        <ChartRow key={`${l.group ?? ""}:${l.name}`} row={l} max={max} />
      ))}
    </div>
  );
}

function LayerTable({ layers }: { layers: LayerRow[] }) {
  return (
    <div className="overflow-hidden rounded-lg border border-border">
      <div className="custom-scrollbar overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-muted/40 text-left text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Layer</th>
              <th className="px-3 py-2 font-medium">State</th>
              <th className="px-3 py-2 font-medium">Runs</th>
              <th className="px-3 py-2 text-right font-medium">Time</th>
            </tr>
          </thead>
          <tbody>
            {layers.map((l) => (
              <tr key={`${l.group ?? ""}:${l.name}`} className="border-t border-border align-top">
                <td className="px-3 py-2">
                  <p>{l.label || l.name}</p>
                  {l.summary && <p className="text-muted-foreground">{l.summary}</p>}
                  {l.error && <p className="text-red">{l.error}</p>}
                </td>
                <td className="px-3 py-2 capitalize">{l.state ?? "pending"}</td>
                <td className="px-3 py-2 font-mono">{l.runs ?? 0}</td>
                <td className="px-3 py-2 text-right font-mono">
                  {l.ms != null ? formatDuration(l.ms) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function PlanningReport({ runId }: { runId: string }) {
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: QK.runReport(runId),
    queryFn: () => runsApi.report(runId) as unknown as Promise<Report>,
    refetchInterval: (q) =>
      (q.state.data as Report | undefined)?.run?.status === "running" ? 3000 : false,
  });
  if (isLoading)
    return (
      <div className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading report…
      </div>
    );
  if (error || !data) return <ErrorState error={error} onRetry={() => void refetch()} />;
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="Started" value={data.started_at ? formatTimestamp(data.started_at) : "—"} />
        <Stat label="Duration" value={formatDuration(data.duration_ms)} />
        <Stat label="Working" value={formatDuration(data.working_ms)} />
        <Stat label="Waiting on you" value={formatDuration(data.waiting_ms)} />
      </div>
      <Section title="Time per layer">
        <TimeChart layers={data.layers} />
      </Section>
      <Section title="Layers">
        <LayerTable layers={data.layers} />
      </Section>
      {data.decisions.length > 0 && (
        <Section title="Questions asked">
          <ul className="space-y-1.5 text-xs">
            {data.decisions.map((d) => (
              <li key={d.id} className="rounded-lg border border-border p-2">
                <p className="font-medium">{d.title || d.kind}</p>
                <p className="text-muted-foreground">
                  {d.choice ? `Answered "${d.choice}"${d.by ? ` by ${d.by}` : ""}` : "Not answered"}
                  {d.waited_ms != null ? ` after ${formatDuration(d.waited_ms)}` : ""}
                  {d.extended ? ` · extended ${d.extended}×` : ""}
                </p>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {(data.calls.length > 0 || data.models.length > 0) && (
        <Section title="Calls">
          <div className="flex flex-wrap gap-1.5">
            {data.calls.map((c) => (
              <span
                key={c.kind}
                className="rounded-full border border-border px-2 py-0.5 font-mono text-[11px]"
              >
                {c.kind} × {c.count}
              </span>
            ))}
            {data.models.map((m) => (
              <span
                key={m.model}
                className="rounded-full border border-primary/30 bg-primary/5 px-2 py-0.5 font-mono text-[11px]"
              >
                {m.model} × {m.count}
              </span>
            ))}
          </div>
        </Section>
      )}
      {data.rewinds.length > 0 && (
        <Section title="Rewinds">
          <ul className="space-y-1 text-xs text-muted-foreground">
            {data.rewinds.map((r, i) => (
              <li key={i}>
                Round {r.round ?? i + 1}: back to <span className="text-foreground">{r.to}</span>
                {r.reason ? ` — ${r.reason}` : ""}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {data.errors.length > 0 && (
        <Section title="Errors">
          <ul className="space-y-1 text-xs text-red">
            {data.errors.map((e, i) => (
              <li key={i}>
                {typeof e === "string"
                  ? e
                  : `${e.layer ? `${e.layer}: ` : ""}${e.message ?? e.error ?? ""}`}
              </li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  );
}
