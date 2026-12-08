/**
 * The planning history: every planning or agent run the server knows, with start time,
 * duration, progress, and the outcome or failure reason. Searchable, filterable by outcome,
 * grouped by day; selecting a run replays it. The server keeps only recent runs, hence `older`.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Search } from "lucide-react";

import { QK } from "@/api/queryKeys";
import { runsApi, type BackgroundRun, type RunKind } from "@/api/runs";
import { Input } from "@/components/ui/input";
import { ErrorState } from "@/components/ui/ErrorState";
import { formatDuration, parseServerTime } from "@/lib/status";
import { cn } from "@/lib/utils";

import { RunProgressBar } from "./RunProgress";
import { runOutputName, runStatusMeta } from "./runMeta";

export interface OlderEntry {
  id: string;
  title: string;
  createdAt: string;
  status: string;
  detail?: string | undefined;
}

type Outcome = "all" | "running" | "completed" | "failed";

function dayLabel(t: number): string {
  const d = new Date(t);
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === yesterday.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function runTimes(run: BackgroundRun): { start: number; ms: number | null } {
  const start = parseServerTime(run.created_at);
  const end = run.finished_at
    ? parseServerTime(run.finished_at)
    : run.status === "running"
      ? Date.now()
      : NaN;
  return { start, ms: Number.isFinite(end) && Number.isFinite(start) ? end - start : null };
}

function processUsed(run: BackgroundRun): string | null {
  const pk = (
    run.request as { process_knowledge?: { document_ids?: unknown[] } } | null | undefined
  )?.process_knowledge;
  const n = pk?.document_ids?.length ?? 0;
  return n ? `${n} process doc${n === 1 ? "" : "s"}` : null;
}

function RunRow({ run, onSelect }: { run: BackgroundRun; onSelect: () => void }) {
  const status = runStatusMeta(run.status);
  const Icon = status.icon;
  const { start, ms } = runTimes(run);
  const out = runOutputName(run);
  const proc = processUsed(run);
  return (
    <button
      type="button"
      onClick={onSelect}
      className="w-full rounded-lg border border-border p-3 text-left hover:border-border-strong hover:bg-accent/30"
    >
      <div className="flex items-start gap-2">
        <Icon
          className={cn(
            "mt-0.5 h-4 w-4 shrink-0",
            status.className,
            run.status === "running" && "animate-spin",
          )}
        />
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-sm font-medium">{run.title}</p>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            {Number.isFinite(start)
              ? new Date(start).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
              : ""}
            {ms !== null ? ` · ${formatDuration(ms)}` : ""}
            {out ? ` · ${out}` : ""}
            {proc ? ` · ${proc}` : ""}
          </p>
          {run.status === "running" && <RunProgressBar run={run} className="mt-2 h-1" />}
          {run.status === "failed" && run.error && (
            <p className="mt-1 line-clamp-2 text-[11px] text-red">{run.error}</p>
          )}
        </div>
      </div>
    </button>
  );
}

function OlderRow({ entry, onSelect }: { entry: OlderEntry; onSelect: () => void }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className="w-full rounded-lg border border-dashed border-border p-3 text-left hover:bg-accent/30"
    >
      <p className="line-clamp-2 text-sm">{entry.title}</p>
      <p className="mt-0.5 text-[11px] text-muted-foreground">
        {new Date(parseServerTime(entry.createdAt)).toLocaleString()} · {entry.status}
        {entry.detail ? ` · ${entry.detail}` : ""}
      </p>
    </button>
  );
}

function Summary({ runs }: { runs: BackgroundRun[] }) {
  const done = runs.filter((r) => r.status === "completed").length;
  const failed = runs.filter((r) => r.status === "failed").length;
  const running = runs.filter((r) => r.status === "running").length;
  return (
    <p className="text-xs text-muted-foreground">
      {runs.length} run{runs.length === 1 ? "" : "s"} · {done} completed · {failed} failed
      {running ? ` · ${running} running` : ""}
    </p>
  );
}

export function PlanningHistory({
  kind,
  older = [],
  onSelect,
  onSelectOlder,
}: {
  kind: RunKind;
  older?: OlderEntry[];
  onSelect: (run: BackgroundRun) => void;
  onSelectOlder?: ((entry: OlderEntry) => void) | undefined;
}) {
  const [q, setQ] = useState("");
  const [outcome, setOutcome] = useState<Outcome>("all");
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: QK.runHistory(kind),
    queryFn: () => runsApi.list({ kind, limit: 100 }),
    refetchInterval: 10_000,
  });

  const groups = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const list = (data ?? [])
      .filter((r) => outcome === "all" || r.status === outcome)
      .filter(
        (r) =>
          !needle ||
          r.title.toLowerCase().includes(needle) ||
          (runOutputName(r) ?? "").toLowerCase().includes(needle),
      )
      .sort((a, b) => parseServerTime(b.created_at) - parseServerTime(a.created_at));
    const out: Array<{ day: string; runs: BackgroundRun[] }> = [];
    for (const r of list) {
      const day = dayLabel(parseServerTime(r.created_at));
      const last = out[out.length - 1];
      if (last && last.day === day) last.runs.push(r);
      else out.push({ day, runs: [r] });
    }
    return out;
  }, [data, q, outcome]);

  const serverIds = new Set((data ?? []).map((r) => r.id));
  const olderShown = older.filter(
    (o) => !serverIds.has(o.id) && (!q || o.title.toLowerCase().includes(q.toLowerCase())),
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 flex-1">
          <Search className="absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search runs"
            className="h-8 pl-8 text-sm"
          />
        </div>
        <div className="flex gap-1">
          {(["all", "running", "completed", "failed"] as const).map((o) => (
            <button
              key={o}
              type="button"
              onClick={() => setOutcome(o)}
              className={cn(
                "rounded-md border px-2 py-1 text-xs capitalize",
                outcome === o
                  ? "border-primary/50 bg-primary/10 text-foreground"
                  : "border-border text-muted-foreground hover:bg-accent/40",
              )}
            >
              {o}
            </button>
          ))}
        </div>
      </div>
      {isLoading && (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading history…
        </div>
      )}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {data && <Summary runs={data} />}
      {groups.map((g) => (
        <div key={g.day} className="space-y-2">
          <p className="eyebrow">{g.day}</p>
          {g.runs.map((r) => (
            <RunRow key={r.id} run={r} onSelect={() => onSelect(r)} />
          ))}
        </div>
      ))}
      {data && !groups.length && !olderShown.length && (
        <p className="text-sm text-muted-foreground">No runs match.</p>
      )}
      {olderShown.length > 0 && (
        <div className="space-y-2">
          <p className="eyebrow">Older — no longer on the server</p>
          {olderShown.map((o) => (
            <OlderRow key={o.id} entry={o} onSelect={() => onSelectOlder?.(o)} />
          ))}
        </div>
      )}
    </div>
  );
}
