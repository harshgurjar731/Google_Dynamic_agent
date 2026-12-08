/**
 * The live per-step timeline of a workflow execution. Steps sharing a `parallel_group` are drawn
 * as one block (a flat list would imply an ordering the runtime never had). Bar widths are
 * relative; a running step's elapsed time comes from its start against one shared ticking clock.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  CheckCircle2,
  Circle,
  CircleSlash,
  Clock,
  Loader2,
  PauseCircle,
  XCircle,
} from "lucide-react";

import { formatDuration, parseServerTime, stepTypeIdentity } from "@/lib/status";
import { cn } from "@/lib/utils";

import type { LiveStep, StepState } from "./live/runModel";

export type StepActions = (step: LiveStep) => ReactNode;

export function rowState(s: LiveStep): StepState {
  return s.state;
}

export function StateIcon({ state, className }: { state: StepState; className?: string }) {
  const c = cn("h-4 w-4 shrink-0", className);
  switch (state) {
    case "running":
      return <Loader2 className={cn(c, "animate-spin text-primary")} />;
    case "completed":
      return <CheckCircle2 className={cn(c, "text-emerald-400")} />;
    case "failed":
      return <XCircle className={cn(c, "text-red-400")} />;
    case "waiting":
      return <PauseCircle className={cn(c, "text-amber-400")} />;
    case "skipped":
    case "cancelled":
      return <CircleSlash className={cn(c, "text-muted-foreground/60")} />;
    default:
      return <Circle className={cn(c, "text-muted-foreground/40")} />;
  }
}

export function prettyName(id: string): string {
  return id.replace(/^step_/, "").replace(/_/g, " ");
}

export function stepElapsed(s: LiveStep, now: number): number | null {
  if (s.durationMs != null) return s.durationMs;
  if (s.state === "running" && s.startedAt) {
    const t = parseServerTime(s.startedAt);
    return Number.isFinite(t) ? Math.max(0, now - t) : null;
  }
  return null;
}

export function PreviewBlock({ value }: { value: unknown }) {
  if (value === undefined || value === null || value === "") return null;
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <pre className="custom-scrollbar mt-1 max-h-40 overflow-auto rounded-md bg-muted/40 p-2 font-mono text-[11px] whitespace-pre-wrap">
      {text.length > 4000 ? `${text.slice(0, 4000)}…` : text}
    </pre>
  );
}

function StepRow({
  step,
  now,
  max,
  actions,
}: {
  step: LiveStep;
  now: number;
  max: number;
  actions?: StepActions | undefined;
}) {
  const [open, setOpen] = useState(step.state === "failed");
  const id = stepTypeIdentity(step.type);
  const ms = stepElapsed(step, now);
  const pct = ms && max ? Math.max(2, (ms / max) * 100) : 0;
  return (
    <li
      className={cn(
        "rounded-lg border border-transparent",
        step.state === "failed" && "border-red-500/30 bg-red-500/5",
      )}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2.5 px-2 py-1.5 text-left"
      >
        <StateIcon state={step.state} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm">{prettyName(step.id)}</span>
          <span className={cn("text-[10px] font-semibold uppercase", id.text)}>{id.label}</span>
        </span>
        <span className="hidden w-32 sm:block">
          {pct > 0 && (
            <span className="block h-1.5 overflow-hidden rounded-full bg-muted">
              <span
                className={cn(
                  "block h-full rounded-full",
                  step.state === "failed" ? "bg-red-400" : "bg-primary/70",
                )}
                style={{ width: `${pct}%` }}
              />
            </span>
          )}
        </span>
        <span className="w-14 text-right font-mono text-[11px] text-muted-foreground tabular-nums">
          {ms != null ? formatDuration(ms) : ""}
        </span>
      </button>
      {open && (
        <div className="space-y-1.5 px-9 pb-2 text-xs">
          {step.description && <p className="text-muted-foreground">{step.description}</p>}
          {step.error && <p className="whitespace-pre-wrap text-red-400">{step.error}</p>}
          {step.state === "waiting" && (
            <p className="flex items-center gap-1 text-amber-300">
              <Clock className="h-3 w-3" /> Waiting for a person — see Reviews.
            </p>
          )}
          {step.reported?.output !== undefined && <PreviewBlock value={step.reported.output} />}
          {actions?.(step)}
        </div>
      )}
    </li>
  );
}

export function ExecutionStepTimeline({
  steps,
  actions,
  className,
}: {
  steps: LiveStep[];
  actions?: StepActions;
  className?: string;
}) {
  const [now, setNow] = useState(() => Date.now());
  const live = steps.some((s) => s.state === "running");
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [live]);
  const max = Math.max(1, ...steps.map((s) => stepElapsed(s, now) ?? 0));
  const groups = useMemo(() => {
    const out: Array<{ key: string; parallel: boolean; steps: LiveStep[] }> = [];
    for (const s of steps) {
      const g = s.definition?.parallel_group;
      const last = out[out.length - 1];
      if (g && last && last.key === g) last.steps.push(s);
      else out.push({ key: g ?? s.id, parallel: !!g, steps: [s] });
    }
    return out;
  }, [steps]);
  return (
    <ol className={cn("space-y-0.5", className)}>
      {groups.map((g) =>
        g.parallel && g.steps.length > 1 ? (
          <li key={g.key} className="rounded-lg border border-dashed border-sky-500/30 p-1">
            <p className="px-2 pt-0.5 text-[10px] font-semibold tracking-wider text-sky-400 uppercase">
              In parallel
            </p>
            <ul className="space-y-0.5">
              {g.steps.map((s) => (
                <StepRow key={s.id} step={s} now={now} max={max} actions={actions} />
              ))}
            </ul>
          </li>
        ) : (
          <StepRow key={g.key} step={g.steps[0]!} now={now} max={max} actions={actions} />
        ),
      )}
    </ol>
  );
}
