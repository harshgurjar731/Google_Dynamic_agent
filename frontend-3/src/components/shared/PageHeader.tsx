/** The one page heading used across the control plane: eyebrow, title, lede and actions. */
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  className,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string | undefined;
}) {
  return (
    // Long identifiers (workflow and tool names) wrap instead of widening the page, and the
    // actions wrap onto as many rows as they need: nothing here may force a horizontal scroll.
    <div
      className={cn("flex min-w-0 flex-wrap items-end justify-between gap-x-4 gap-y-3", className)}
    >
      <div className="max-w-full min-w-0 flex-[1_1_22rem] space-y-1.5">
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1 className="font-display text-2xl font-bold tracking-tight [overflow-wrap:anywhere] sm:text-3xl">
          {title}
        </h1>
        {description && (
          <div className="max-w-2xl text-sm [overflow-wrap:anywhere] text-muted-foreground">
            {description}
          </div>
        )}
      </div>
      {actions && (
        <div className="flex max-w-full min-w-0 flex-wrap items-center gap-2">{actions}</div>
      )}
    </div>
  );
}

export function StatTile({
  label,
  value,
  hint,
  className,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  className?: string | undefined;
}) {
  return (
    <div className={cn("rounded-xl border border-border bg-card/60 p-4", className)}>
      <p className="eyebrow">{label}</p>
      <p className="mt-1.5 font-display text-xl font-bold tabular-nums">{value}</p>
      {hint && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
