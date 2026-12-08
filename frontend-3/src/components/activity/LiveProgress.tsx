/** Live numbers for the app's loaders, so a spinner never sits there alone. */
import { useEffect, useState } from "react";

import { opFraction } from "@/lib/ops/describe";
import { cn } from "@/lib/utils";
import { useOpsStore, type TrackedOp } from "@/stores/ops";

import { LiveBar } from "./LiveBar";
import { isLoading, loadPercent, usePageLoad } from "./usePageLoad";

function useTick(ms = 1000, active = true): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms, active]);
  return now;
}

function useNewestPending(): TrackedOp | null {
  return useOpsStore((s) => {
    let best: TrackedOp | null = null;
    for (const op of Object.values(s.ops)) {
      if (op.status !== "pending" || op.background) continue;
      if (!best || op.startedAt > best.startedAt) best = op;
    }
    return best;
  });
}

/**
 * Beside a spinner label: the page-data percentage for "Loading…" (mode "page"), or the newest
 * action's percentage for a busy button (mode "action"); elapsed seconds when unmeasurable.
 */
export function LivePercent({
  mode = "page",
  className,
}: {
  mode?: "page" | "action";
  className?: string | undefined;
}) {
  const page = usePageLoad();
  const op = useNewestPending();
  const now = useTick(1000, mode === "action" ? !!op : isLoading(page));
  let text = "";
  if (mode === "page") {
    const pct = loadPercent(page);
    if (pct !== null && isLoading(page)) text = `${pct}%`;
  } else if (op) {
    const f = opFraction(op);
    text =
      f !== null
        ? `${Math.round(f * 100)}%`
        : `${Math.max(0, Math.round((now - op.startedAt) / 1000))}s`;
  }
  if (!text) return null;
  return (
    <span className={cn("font-mono text-[11px] tabular-nums text-muted-foreground", className)}>
      {text}
    </span>
  );
}

/** The header bar of the shared skeletons: percentage and what is still loading. */
export function PageLoadProgress({ className }: { className?: string | undefined }) {
  const page = usePageLoad();
  const loading = isLoading(page);
  const pct = loadPercent(page);
  if (!loading) return null;
  const waiting = Object.values(page.pending);
  return (
    <div className={cn("space-y-1.5", className)}>
      <LiveBar value={pct} />
      <div className="flex items-center justify-between gap-3 text-[11px] text-muted-foreground">
        <span className="truncate">Loading {waiting.slice(0, 2).join(", ") || "page data"}…</span>
        {pct !== null && <span className="font-mono tabular-nums">{pct}%</span>}
      </div>
    </div>
  );
}
