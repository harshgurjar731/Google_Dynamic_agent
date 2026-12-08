/**
 * The React Flow step node card: type icon and colour, name, configuration facts, validation
 * markers, and the revision diff ring and badge.
 */
import { memo } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { AlertTriangle, CheckCircle2, Flag, Loader2, XCircle } from "lucide-react";

import { stepTypeIdentity } from "@/lib/status";
import { cn } from "@/lib/utils";

import { summarizeStep, useStepCatalog } from "./stepSummary";
import type { StepFlowNode } from "./types";

const DIFF_RING: Record<string, string> = {
  added: "ring-2 ring-emerald-400/70",
  changed: "ring-2 ring-amber-400/70",
  removed: "opacity-50 ring-2 ring-red-400/60 [&_*]:line-through",
};
const DIFF_BADGE: Record<string, string> = {
  added: "bg-emerald-500 text-white",
  changed: "bg-amber-500 text-black",
  removed: "bg-red-500 text-white",
};

function RunMark({ state }: { state: string }) {
  const s = state.toLowerCase();
  if (s === "running" || s === "active")
    return <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />;
  if (s === "completed" || s === "done")
    return <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />;
  if (s === "failed") return <XCircle className="h-3.5 w-3.5 text-red-400" />;
  return null;
}

function StepNodeImpl({ data, selected }: NodeProps<StepFlowNode>) {
  const catalog = useStepCatalog();
  const { step, isEntry, issues = [], diff, runState } = data;
  const id = stepTypeIdentity(step.type);
  const Icon = id.icon;
  const summary = data.summary ?? summarizeStep(step, catalog);
  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.filter((i) => i.severity === "warning").length;
  return (
    <div
      className={cn(
        "relative w-[260px] rounded-xl border bg-card px-3 py-2.5 shadow-sm transition-shadow",
        selected ? "border-primary shadow-[0_0_0_3px_var(--glow)]" : "border-border",
        errors > 0 && "border-red-500/60",
        diff && DIFF_RING[diff],
      )}
    >
      <Handle
        type="target"
        position={Position.Top}
        className="!h-2 !w-2 !border-border !bg-muted"
      />
      {diff && (
        <span
          className={cn(
            "absolute -top-2 -right-2 rounded-full px-1.5 py-px text-[9px] font-bold uppercase",
            DIFF_BADGE[diff],
          )}
        >
          {diff}
        </span>
      )}
      <div className="flex items-start gap-2">
        <span
          className={cn(
            "mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md border",
            id.className,
          )}
        >
          <Icon className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <p className="truncate text-sm font-medium" title={summary.title}>
              {summary.title}
            </p>
            {isEntry && <Flag className="h-3 w-3 shrink-0 text-primary" aria-label="Entry step" />}
            {runState && <RunMark state={runState} />}
          </div>
          <p className={cn("text-[10px] font-semibold tracking-wider uppercase", id.text)}>
            {id.label}
            {summary.title !== step.id && (
              <span className="ml-1 font-mono font-normal normal-case text-muted-foreground">
                {step.id}
              </span>
            )}
          </p>
          {summary.facts.slice(0, 2).map((f) => (
            <p key={f.label} className="truncate text-[11px] text-muted-foreground" title={f.value}>
              <span className="text-muted-foreground/70">{f.label}:</span> {f.value}
            </p>
          ))}
        </div>
      </div>
      {(errors > 0 || warnings > 0) && (
        <div className="mt-1.5 flex gap-2 text-[10px]">
          {errors > 0 && (
            <span className="flex items-center gap-0.5 text-red-400">
              <XCircle className="h-3 w-3" /> {errors}
            </span>
          )}
          {warnings > 0 && (
            <span className="flex items-center gap-0.5 text-amber-400">
              <AlertTriangle className="h-3 w-3" /> {warnings}
            </span>
          )}
        </div>
      )}
      <Handle
        type="source"
        position={Position.Bottom}
        className="!h-2 !w-2 !border-border !bg-muted"
      />
    </div>
  );
}

export const StepNode = memo(StepNodeImpl);

export const stepNodeTypes = { step: StepNode };
