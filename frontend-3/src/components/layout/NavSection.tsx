/**
 * The shared building blocks of both sidebars (the user app's and the admin console's):
 * a collapsible section heading, a link, a footer button and a header icon button.
 */
import type { ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import { ChevronDown, type LucideIcon } from "lucide-react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

export const footerButton =
  "flex w-full items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground";

export const headerIconButton =
  "inline-flex h-8 w-8 items-center justify-center rounded-md border border-transparent text-muted-foreground transition-colors hover:border-border hover:bg-accent hover:text-foreground";

export function NavSection({
  label,
  collapsed = false,
  folded = false,
  onToggle,
  children,
}: {
  label: string;
  collapsed?: boolean;
  folded?: boolean;
  onToggle?: (() => void) | undefined;
  children: ReactNode;
}) {
  return (
    <div className="space-y-0.5">
      {collapsed ? (
        <div className="mx-auto my-2 h-px w-6 bg-border" aria-hidden />
      ) : (
        <button
          type="button"
          onClick={onToggle}
          disabled={!onToggle}
          aria-expanded={!folded}
          className="flex w-full items-center justify-between px-2.5 pt-3 pb-1 text-left eyebrow hover:text-foreground disabled:cursor-default"
        >
          <span>{label}</span>
          {onToggle && (
            <ChevronDown className={cn("h-3 w-3 transition-transform", folded && "-rotate-90")} />
          )}
        </button>
      )}
      {!folded && <div className="space-y-0.5">{children}</div>}
    </div>
  );
}

export function NavLink({
  to,
  label,
  icon: Icon,
  active,
  collapsed = false,
  onClick,
  badge,
}: {
  to: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
  collapsed?: boolean;
  onClick?: (() => void) | undefined;
  badge?: ReactNode;
}) {
  const link = (
    <Link
      to={to}
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={cn(
        "group relative flex items-center gap-2.5 rounded-md text-sm transition-colors",
        collapsed ? "mx-auto h-9 w-9 justify-center" : "px-2.5 py-1.5",
        active
          ? "bg-primary/10 text-foreground"
          : "text-muted-foreground hover:bg-accent hover:text-foreground",
      )}
    >
      {active && !collapsed && (
        <span
          className="absolute top-1.5 bottom-1.5 left-0 w-0.5 rounded-full bg-primary"
          aria-hidden
        />
      )}
      <Icon className={cn("h-4 w-4 shrink-0", active && "text-primary")} />
      {!collapsed && <span className="min-w-0 flex-1 truncate">{label}</span>}
      {!collapsed && badge}
    </Link>
  );
  if (!collapsed) return link;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}
