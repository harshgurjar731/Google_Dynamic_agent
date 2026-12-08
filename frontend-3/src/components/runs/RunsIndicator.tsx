/** The header indicator for background runs: what is still going, and what finished while away. */
import { useMemo } from "react";
import { Activity, Square, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { stopRun } from "@/lib/runs/connections";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";
import { useRunsStore, type TrackedRun } from "@/stores/runs";

import { RunProgressBar, runPercent } from "./RunProgress";
import { runKindMeta, runOutputName, runStatusMeta, useOpenRun } from "./runMeta";

function RunRow({ run, onOpen }: { run: TrackedRun; onOpen: () => void }) {
  const kind = runKindMeta(run.kind);
  const status = runStatusMeta(run.status);
  const StatusIcon = status.icon;
  const name = runOutputName(run);
  return (
    <div className="group rounded-lg border border-transparent p-2 hover:border-border hover:bg-accent/40">
      <button type="button" onClick={onOpen} className="flex w-full items-start gap-2 text-left">
        <StatusIcon
          className={cn(
            "mt-0.5 h-4 w-4 shrink-0",
            status.className,
            run.status === "running" && "animate-spin",
          )}
        />
        <div className="min-w-0 flex-1">
          <p
            className={cn(
              "truncate text-sm",
              !run.seen && run.status !== "running" && "font-semibold",
            )}
          >
            {run.title}
          </p>
          <p className="truncate text-[11px] text-muted-foreground">
            {kind.label}
            {name ? ` · ${name}` : ""} · {formatRelative(run.finished_at ?? run.created_at)}
          </p>
        </div>
      </button>
      {run.status === "running" && (
        <div className="mt-2 flex items-center gap-2 pl-6">
          <RunProgressBar run={run} className="h-1" />
          <button
            type="button"
            className="rounded p-0.5 text-muted-foreground hover:text-red"
            onClick={() => void stopRun(run.id)}
            title="Stop"
          >
            <Square className="h-3 w-3" />
          </button>
        </div>
      )}
      {run.status === "failed" && run.error && (
        <p className="mt-1 line-clamp-2 pl-6 text-[11px] text-red">{run.error}</p>
      )}
    </div>
  );
}

export function RunsIndicator() {
  const runs = useRunsStore((s) => s.runs);
  const clearFinished = useRunsStore((s) => s.clearFinished);
  const open = useOpenRun();
  const list = useMemo(
    () =>
      Object.values(runs).sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? "")),
    [runs],
  );
  const running = list.filter((r) => r.status === "running");
  const unseen = list.filter((r) => r.status !== "running" && !r.seen).length;
  const measured = running.map(runPercent).filter((p): p is number => p !== null);
  const avg = measured.length
    ? Math.round(measured.reduce((a, b) => a + b, 0) / measured.length)
    : null;
  if (!list.length) return null;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="sm" className="relative gap-1.5" aria-label="Background runs">
          <Activity className={cn("h-4 w-4", running.length && "text-primary")} />
          {running.length > 0 && (
            <span className="font-mono text-[11px] tabular-nums">
              {avg !== null ? `${avg}%` : running.length}
            </span>
          )}
          {unseen > 0 && (
            <span className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[9px] font-bold text-primary-foreground">
              {unseen}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-2">
        <div className="flex items-center justify-between px-2 pb-2">
          <p className="eyebrow">Background runs</p>
          {list.length > running.length && (
            <Button size="xs" variant="ghost" onClick={clearFinished}>
              <Trash2 />
              Clear finished
            </Button>
          )}
        </div>
        <div className="custom-scrollbar max-h-96 space-y-1 overflow-y-auto">
          {list.map((r) => (
            <RunRow key={r.id} run={r} onOpen={() => open(r)} />
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
