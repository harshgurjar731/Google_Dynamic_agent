/**
 * The bar across the top of every page: where you are on the left (breadcrumb), and everything
 * that is not a page on the right (status, background runs, notifications, API docs, theme,
 * account). What a page says it shows wins in the breadcrumb; the route names the rest.
 */
import { Fragment, type ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import { BookOpen, ChevronRight, Menu, PanelLeftClose, PanelLeftOpen } from "lucide-react";

import { WorkspaceSwitcher, UserMenu } from "@/components/auth/AccountMenus";
import { NotificationsIndicator } from "@/components/runs/NotificationsIndicator";
import { RunsIndicator } from "@/components/runs/RunsIndicator";
import { cn } from "@/lib/utils";

import { HealthIndicator } from "./HealthIndicator";
import { headerIconButton } from "./NavSection";
import { routeCrumbs, usePageCrumbStore, type Crumb } from "./pageCrumbs";
import { ThemeToggle } from "./ThemeToggle";
import { useNavSections } from "./useNav";

export function HeaderBar({
  left,
  right,
  className,
}: {
  left: ReactNode;
  right: ReactNode;
  className?: string;
}) {
  return (
    <header
      className={cn(
        "sticky top-0 z-20 flex h-14 shrink-0 items-center gap-2 border-b border-border bg-background/80 px-3 backdrop-blur-md sm:px-4",
        className,
      )}
    >
      <div className="flex min-w-0 flex-1 items-center gap-2">{left}</div>
      <div className="flex shrink-0 items-center gap-1.5">{right}</div>
    </header>
  );
}

export function Breadcrumb({ root, crumbs }: { root?: Crumb | null | undefined; crumbs: Crumb[] }) {
  const all = [...(root ? [root] : []), ...crumbs];
  if (!all.length) return null;
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1 text-sm">
      {all.map((c, i) => {
        const last = i === all.length - 1;
        return (
          <Fragment key={`${i}:${c.label}`}>
            {i > 0 && <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground/60" />}
            {c.to && !last ? (
              <Link to={c.to} className="truncate text-muted-foreground hover:text-foreground">
                {c.label}
              </Link>
            ) : (
              <span
                className={cn(
                  "truncate",
                  last ? "font-medium text-foreground" : "text-muted-foreground",
                )}
              >
                {c.label}
              </span>
            )}
          </Fragment>
        );
      })}
    </nav>
  );
}

function usePageCrumbsFor(pathname: string): Crumb[] {
  const { path, crumbs } = usePageCrumbStore();
  return path === pathname && crumbs ? crumbs : routeCrumbs(pathname);
}

export function AppHeader({
  collapsed,
  onToggleCollapsed,
  onOpenMobile,
}: {
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onOpenMobile: () => void;
}) {
  const { active, pathname } = useNavSections();
  const crumbs = usePageCrumbsFor(pathname);
  const root: Crumb | null = active ? { label: active.label, to: active.to } : null;
  return (
    <HeaderBar
      left={
        <>
          <button
            type="button"
            className={cn(headerIconButton, "md:hidden")}
            onClick={onOpenMobile}
            aria-label="Open menu"
          >
            <Menu className="h-4 w-4" />
          </button>
          <button
            type="button"
            className={cn(headerIconButton, "hidden md:inline-flex")}
            onClick={onToggleCollapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </button>
          <Breadcrumb root={root} crumbs={crumbs} />
        </>
      }
      right={
        <>
          <HealthIndicator />
          <RunsIndicator />
          <NotificationsIndicator />
          <a
            href="/docs"
            target="_blank"
            rel="noreferrer"
            className={cn(headerIconButton, "hidden sm:inline-flex")}
            title="API docs"
          >
            <BookOpen className="h-4 w-4" />
          </a>
          <ThemeToggle />
          <span className="hidden lg:block">
            <WorkspaceSwitcher />
          </span>
          <UserMenu />
        </>
      }
    />
  );
}
