/**
 * Progress notices for background syntheses and rebuilds. While a run's dialog is open its
 * progress shows there; once closed, a notice appears here with a way back. Closing only hides it.
 */
import { ChevronDown, ChevronUp, ExternalLink, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { synthesisTask } from "@/lib/runs/synthesis";
import { useElapsed } from "@/lib/runs/useRun";
import { useRunUiStore, type TrackedRun } from "@/stores/runs";

import { RunProgressBar, runPercent } from "./RunProgress";
import { formatElapsed, runKindMeta, useOpenRun } from "./runMeta";

export function RunNotice({ run }: { run: TrackedRun }) {
  const minimized = useRunUiStore((s) => !!s.minimized[run.id]);
  const { setMinimized, dismiss } = useRunUiStore.getState();
  const open = useOpenRun();
  const elapsed = useElapsed(run.created_at, run.status === "running", run.finished_at);
  const meta = runKindMeta(run.kind);
  const Icon = meta.icon;
  const pct = runPercent(run);
  return (
    <div className="glass-elevated pointer-events-auto w-80 rounded-xl p-3 text-sm">
      <div className="flex items-center gap-2">
        <Icon className="h-4 w-4 shrink-0 text-primary" />
        <p className="min-w-0 flex-1 truncate font-medium">{synthesisTask(run)}</p>
        <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
          {pct !== null ? `${pct}%` : formatElapsed(elapsed)}
        </span>
        <button
          type="button"
          className="rounded p-0.5 text-muted-foreground hover:text-foreground"
          onClick={() => setMinimized(run.id, !minimized)}
          aria-label={minimized ? "Expand" : "Minimise"}
        >
          {minimized ? (
            <ChevronUp className="h-3.5 w-3.5" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5" />
          )}
        </button>
        <button
          type="button"
          className="rounded p-0.5 text-muted-foreground hover:text-foreground"
          onClick={() => dismiss(run.id)}
          aria-label="Close"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      {!minimized && (
        <div className="mt-2 space-y-2">
          <p className="text-xs text-muted-foreground">
            {meta.label} · {run.progress?.label || "starting"}
          </p>
          <RunProgressBar run={run} className="h-1" />
          {run.progress?.note && (
            <p className="truncate text-[11px] text-muted-foreground">{run.progress.note}</p>
          )}
          <div className="flex justify-end">
            <Button size="xs" variant="ghost" onClick={() => open(run)}>
              <ExternalLink />
              Open
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
