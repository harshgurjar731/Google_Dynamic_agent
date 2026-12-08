/** Shows a workflow's validation result: a summary of errors and warnings, and the issue list. */
import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";

import { cn } from "@/lib/utils";
import type { ValidationIssue, ValidationResult } from "@/types";

export function ValidationSummary({
  result,
  className,
}: {
  result: ValidationResult | null | undefined;
  className?: string;
}) {
  if (!result) return null;
  const issues = result.issues ?? [];
  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.filter((i) => i.severity === "warning").length;
  if (!errors && !warnings)
    return (
      <p className={cn("flex items-center gap-1.5 text-xs text-emerald-400", className)}>
        <CheckCircle2 className="h-3.5 w-3.5" /> Valid — no problems found
      </p>
    );
  return (
    <p className={cn("flex items-center gap-3 text-xs", className)}>
      {errors > 0 && (
        <span className="flex items-center gap-1 text-red-400">
          <XCircle className="h-3.5 w-3.5" /> {errors} error{errors === 1 ? "" : "s"}
        </span>
      )}
      {warnings > 0 && (
        <span className="flex items-center gap-1 text-amber-400">
          <AlertTriangle className="h-3.5 w-3.5" /> {warnings} warning{warnings === 1 ? "" : "s"}
        </span>
      )}
    </p>
  );
}

const ICON = { error: XCircle, warning: AlertTriangle, info: Info } as const;
const TONE = { error: "text-red-400", warning: "text-amber-400", info: "text-sky-400" } as const;

export function IssueList({
  issues,
  onSelect,
  className,
}: {
  issues: ValidationIssue[];
  onSelect?: ((stepId: string) => void) | undefined;
  className?: string | undefined;
}) {
  if (!issues.length) return null;
  return (
    <ul className={cn("space-y-1", className)}>
      {issues.map((i, k) => {
        const Icon = ICON[i.severity] ?? Info;
        const clickable = !!(onSelect && i.step_id);
        return (
          <li key={k}>
            <button
              type="button"
              disabled={!clickable}
              onClick={() => i.step_id && onSelect?.(i.step_id)}
              className={cn(
                "flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left text-xs",
                clickable && "hover:bg-accent/40",
              )}
            >
              <Icon className={cn("mt-px h-3.5 w-3.5 shrink-0", TONE[i.severity])} />
              <span className="min-w-0">
                {i.step_id && (
                  <span className="mr-1 font-mono text-muted-foreground">{i.step_id}:</span>
                )}
                {i.message}
                {i.fix && <span className="block text-muted-foreground">Fix: {i.fix}</span>}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
