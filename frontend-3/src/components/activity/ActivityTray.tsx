/**
 * The actions in flight on every page: what each is doing now, how far it has measurably got,
 * and how long it has taken. It sits above dialogs. Closing a card only hides it.
 */
import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, Loader2, X, XCircle } from "lucide-react";

import { RunNotice } from "@/components/runs/RunNotices";
import { formatElapsed } from "@/components/runs/runMeta";
import { opActivity, opCount, opDetail, opFraction } from "@/lib/ops/describe";
import { useRunNotices } from "@/lib/runs/synthesis";
import { cn } from "@/lib/utils";
import { useOpsStore, type TrackedOp } from "@/stores/ops";

import { LiveBar } from "./LiveBar";

function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

/** Actions first (newest first), then slow reads. */
function rows(ops: Record<string, TrackedOp>, hidden: Set<string>): TrackedOp[] {
  return Object.values(ops)
    .filter((o) => !hidden.has(o.id))
    .sort((a, b) => Number(a.background) - Number(b.background) || b.startedAt - a.startedAt)
    .slice(0, 4);
}

function OpCard({ op, now, onClose }: { op: TrackedOp; now: number; onClose: () => void }) {
  const fraction = opFraction(op);
  const count = opCount(op);
  const detail = opDetail(op);
  const elapsed = (op.finishedAt ?? now) - op.startedAt;
  return (
    <div className="glass-elevated pointer-events-auto w-80 rounded-xl p-3 text-sm">
      <div className="flex items-start gap-2">
        {op.status === "pending" ? (
          <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-primary" />
        ) : op.status === "completed" ? (
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald" />
        ) : (
          <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red" />
        )}
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <p className="truncate font-medium">{op.label}</p>
            <span className="shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground">
              {formatElapsed(elapsed)}
            </span>
          </div>
          <p
            className={cn(
              "truncate text-xs",
              op.status === "failed" ? "text-red" : "text-muted-foreground",
            )}
          >
            {opActivity(op)}
          </p>
          {detail && op.status === "pending" && (
            <p className="truncate text-[11px] text-muted-foreground/80">{detail}</p>
          )}
          {op.status === "pending" && (
            <div className="mt-2 flex items-center gap-2">
              <LiveBar value={fraction === null ? null : fraction * 100} className="h-1" />
              {count && (
                <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                  {count}
                </span>
              )}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
          aria-label="Hide"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}

export function ActivityTray() {
  const ops = useOpsStore((s) => s.ops);
  const notices = useRunNotices();
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const list = useMemo(() => rows(ops, hidden), [ops, hidden]);
  const now = useNow(list.some((o) => o.status === "pending"));
  if (!list.length && !notices.length) return null;
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-[60] flex flex-col items-end gap-2">
      {notices.map((run) => (
        <RunNotice key={run.id} run={run} />
      ))}
      {list.map((op) => (
        <OpCard
          key={op.id}
          op={op}
          now={now}
          onClose={() => setHidden((h) => new Set(h).add(op.id))}
        />
      ))}
    </div>
  );
}
