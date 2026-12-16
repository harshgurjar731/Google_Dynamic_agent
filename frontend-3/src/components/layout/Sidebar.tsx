/**
 * The left rail with the pages and nothing else: brand, workspace, then the tabs by section.
 * The phone drawer always shows labels; only the desktop rail collapses to icons. The section
 * holding the current page never folds away; without storage every section starts open.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { MessageSquare } from "lucide-react";

import { BrandMark } from "@/components/auth/AuthParts";
import { WorkspaceSwitcher } from "@/components/auth/AccountMenus";
import { ResizeHandle, type ResizablePanel } from "@/components/shared/ResizeHandle";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { useUiConfig } from "@/lib/uiConfig";
import { cn } from "@/lib/utils";
import { useSessionStore } from "@/stores/sessions";

import { NavLink, NavSection } from "./NavSection";
import { useNavSections } from "./useNav";

const FOLDED_KEY = "nav-folded-sections";

function useFoldedSections(): [Set<string>, (id: string) => void] {
  const [folded, setFolded] = useState<Set<string>>(new Set());
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(FOLDED_KEY);
      if (raw) setFolded(new Set(JSON.parse(raw) as string[]));
    } catch {
      /* every section open */
    }
  }, []);
  const toggle = useCallback((id: string) => {
    setFolded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      try {
        window.localStorage.setItem(FOLDED_KEY, JSON.stringify([...next]));
      } catch {
        /* in memory only */
      }
      return next;
    });
  }, []);
  return [folded, toggle];
}

function SessionRow({
  id,
  title,
  onClick,
}: {
  id: string;
  title: string;
  onClick?: (() => void) | undefined;
}) {
  return (
    <Link
      to="/playground"
      search={{ session: id } as never}
      onClick={onClick}
      className="flex items-center gap-2 rounded-md py-1 pr-2 pl-9 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
    >
      <MessageSquare className="h-3 w-3 shrink-0" />
      <span className="truncate">{title}</span>
    </Link>
  );
}

function NavBody({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onNavigate?: (() => void) | undefined;
}) {
  const cfg = useUiConfig();
  const { sections } = useNavSections();
  const [folded, toggle] = useFoldedSections();
  const sessions = useSessionStore((s) => s.sessions);
  const recent = [...sessions]
    .filter((s) => s.type === "chat")
    .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
    .slice(0, 4);
  const navRef = useRef<HTMLElement | null>(null);
  const activeId = sections.flatMap((s) => s.items).find((i) => i.active)?.id ?? null;
  // Keep the current page's entry in view; "nearest" leaves the scroll alone when it already is.
  useEffect(() => {
    const el = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
    el?.scrollIntoView({ block: "nearest" });
  }, [activeId, collapsed]);
  return (
    <div className="flex h-full flex-col">
      <div
        className={cn(
          "flex h-14 shrink-0 items-center gap-2.5 border-b border-border",
          collapsed ? "justify-center" : "px-3",
        )}
      >
        <Link to="/" onClick={onNavigate} className="flex min-w-0 items-center gap-2.5">
          <BrandMark className="h-8 w-8" />
          {!collapsed && (
            <span className="min-w-0 leading-tight">
              <span className="block truncate font-display text-sm font-bold">
                {cfg.UI_BRAND_TITLE}
              </span>
              <span className="block truncate text-[11px] text-muted-foreground">
                {cfg.UI_BRAND_SUBTITLE}
              </span>
            </span>
          )}
        </Link>
      </div>
      {!collapsed && (
        <div className="border-b border-border px-2 py-1.5">
          <WorkspaceSwitcher />
        </div>
      )}
      <nav
        ref={navRef}
        className="custom-scrollbar min-h-0 flex-1 space-y-1 overflow-y-auto overscroll-contain px-2 py-2"
      >
        {sections.map(({ group, items }) => {
          const holdsActive = items.some((i) => i.active);
          const isFolded = folded.has(group.id) && !holdsActive;
          return (
            <NavSection
              key={group.id}
              label={group.label}
              collapsed={collapsed}
              folded={!collapsed && isFolded}
              onToggle={holdsActive ? undefined : () => toggle(group.id)}
            >
              {items.map((item) => (
                <div key={item.id}>
                  <NavLink
                    to={item.to}
                    label={item.label}
                    icon={item.icon}
                    active={item.active}
                    collapsed={collapsed}
                    onClick={onNavigate}
                  />
                  {item.id === "playground" &&
                    !collapsed &&
                    item.active &&
                    recent.map((s) => (
                      <SessionRow key={s.id} id={s.id} title={s.title} onClick={onNavigate} />
                    ))}
                </div>
              ))}
            </NavSection>
          );
        })}
      </nav>
    </div>
  );
}

export function Sidebar({
  collapsed,
  mobileOpen,
  onCloseMobile,
  resize,
}: {
  collapsed: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  resize: ResizablePanel;
}) {
  return (
    <>
      <aside
        className={cn(
          // Sticky and viewport-tall: the page scrolls, the menu stays put with its own scroll.
          "sticky top-0 hidden h-dvh shrink-0 self-start border-r border-border bg-sidebar md:block",
          !resize.dragging && "transition-[width] duration-200",
        )}
        style={{ width: "var(--nav-w)" }}
      >
        <NavBody collapsed={collapsed} />
        {!collapsed && <ResizeHandle panel={resize} label="Resize menu" />}
      </aside>
      <Sheet open={mobileOpen} onOpenChange={(o) => !o && onCloseMobile()}>
        <SheetContent side="left" className="w-72 p-0">
          <SheetTitle className="sr-only">Menu</SheetTitle>
          <NavBody collapsed={false} onNavigate={onCloseMobile} />
        </SheetContent>
      </Sheet>
    </>
  );
}
