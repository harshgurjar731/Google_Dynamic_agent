/** How far a run has got, 0–100: finished layers plus the running layer's measured share. */
import type { BackgroundRun } from "@/api/runs";
import { LiveBar } from "@/components/activity/LiveBar";
import { cn } from "@/lib/utils";

/** Null while there is nothing to count yet (no manifest). */
export function runPercent(run: Pick<BackgroundRun, "progress" | "status">): number | null {
  if (run.status === "completed") return 100;
  const p = run.progress;
  if (!p || !p.total) return null;
  const f = typeof p.fraction === "number" ? p.fraction : (p.done ?? 0) / p.total;
  return Math.round(Math.max(0, Math.min(1, f)) * 100);
}

export function RunProgressBar({
  run,
  className,
}: {
  run: Pick<BackgroundRun, "progress" | "status">;
  className?: string;
}) {
  const pct = runPercent(run);
  return (
    <LiveBar
      value={run.status === "running" || run.status === "completed" ? pct : 0}
      className={className}
    />
  );
}

export function RunProgressCard({
  run,
  className,
}: {
  run: BackgroundRun;
  className?: string | undefined;
}) {
  const pct = runPercent(run);
  return (
    <div className={cn("space-y-2 rounded-lg border border-border bg-muted/30 p-3", className)}>
      <div className="flex items-center justify-between gap-3 text-xs">
        <span className="truncate font-medium">{run.progress?.label || "Starting…"}</span>
        {pct !== null && (
          <span className="font-mono tabular-nums text-muted-foreground">{pct}%</span>
        )}
      </div>
      <RunProgressBar run={run} />
      {run.progress?.note && (
        <p className="truncate text-[11px] text-muted-foreground">{run.progress.note}</p>
      )}
    </div>
  );
}
