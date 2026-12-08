/**
 * The countdown on a question a run is waiting on: time left and the recommended choice,
 * which is taken when the deadline passes. "Keep waiting" extends it.
 */
import { useEffect, useState } from "react";
import { Hourglass } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { runsApi } from "@/api/runs";
import { Button } from "@/components/ui/button";
import { getRunLog } from "@/lib/runs/connections";
import { cn } from "@/lib/utils";
import { useRunLogVersion } from "@/stores/runs";

function toMs(v: unknown): number | null {
  if (typeof v === "number") return v < 1e12 ? v * 1000 : v;
  if (typeof v === "string") {
    const t = Date.parse(v);
    return Number.isNaN(t) ? null : t;
  }
  return null;
}

/** The deadline from the run's own events, so an extension made in another tab is seen too. */
function useDeadline(runId: string, decisionId: string): number | null {
  useRunLogVersion((s) => s.versions[runId] ?? 0);
  let deadline: number | null = null;
  for (const ev of getRunLog(runId).events) {
    const d = (ev.data ?? {}) as Record<string, unknown>;
    if (String(d["id"] ?? "") !== decisionId) continue;
    if (ev.type === "decision_required" || ev.type === "decision_extended") {
      deadline = toMs(d["deadline"]) ?? deadline;
    }
  }
  return deadline;
}

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return now;
}

function format(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  const m = Math.floor(s / 60);
  return m ? `${m}:${String(s % 60).padStart(2, "0")}` : `${s}s`;
}

export function DecisionCountdown({
  runId,
  decisionId,
  recommended,
  className,
}: {
  runId: string;
  decisionId: string;
  recommended?: string | undefined;
  className?: string | undefined;
}) {
  const deadline = useDeadline(runId, decisionId);
  const now = useNow();
  const [busy, setBusy] = useState(false);
  if (!deadline) return null;
  const left = deadline - now;
  const extend = async () => {
    setBusy(true);
    try {
      await runsApi.extendDecision(runId, decisionId, 300);
    } catch (e) {
      toast.error(`Could not extend: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-lg border border-amber/30 bg-amber/5 px-3 py-2 text-xs",
        className,
      )}
    >
      <Hourglass className="h-3.5 w-3.5 text-amber" />
      <span className="text-muted-foreground">
        {left > 0 ? (
          <>
            <span className="font-mono font-semibold tabular-nums text-foreground">
              {format(left)}
            </span>{" "}
            left
            {recommended ? (
              <>
                {" "}
                — then <span className="font-medium text-foreground">{recommended}</span> is chosen
                for you
              </>
            ) : null}
          </>
        ) : (
          "Time is up — the recommended choice is being taken."
        )}
      </span>
      {left > 0 && (
        <Button
          size="xs"
          variant="outline"
          className="ml-auto"
          disabled={busy}
          onClick={() => void extend()}
        >
          Keep waiting
        </Button>
      )}
    </div>
  );
}
