/** A glass-surface panel (the `glass` utility) with an optional header row. */
import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "@/lib/utils";

export interface GlassPanelProps extends HTMLAttributes<HTMLDivElement> {
  padding?: "none" | "sm" | "md" | "lg";
  elevated?: boolean;
}

const PAD = { none: "", sm: "p-3", md: "p-5", lg: "p-6" } as const;

export function GlassPanel({
  padding = "md",
  elevated = false,
  className,
  children,
  ...rest
}: GlassPanelProps) {
  return (
    <div
      className={cn(elevated ? "glass-elevated" : "glass", "rounded-xl", PAD[padding], className)}
      {...rest}
    >
      {children}
    </div>
  );
}

export function GlassPanelHeader({
  title,
  description,
  actions,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string | undefined;
}) {
  return (
    <div className={cn("mb-4 flex items-start justify-between gap-3", className)}>
      <div className="min-w-0">
        <h3 className="text-sm font-semibold">{title}</h3>
        {description && <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-1.5">{actions}</div>}
    </div>
  );
}
