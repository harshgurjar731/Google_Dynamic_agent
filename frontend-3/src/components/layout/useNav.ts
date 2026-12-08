/**
 * The menu as this user sees it: sections, pages in the saved order with their renamed labels,
 * only what the role can open, and the current page (only the most specific item lights up).
 */
import { useMemo } from "react";
import { useRouterState } from "@tanstack/react-router";

import { canOpen, useCurrentUser } from "@/lib/auth";
import { useUiConfig } from "@/lib/uiConfig";

import {
  arrangeNav,
  navItemFor,
  NAV_GROUPS,
  parseNavLayout,
  type ArrangedItem,
  type NavGroup,
} from "./nav-items";

export interface ShownNavItem extends ArrangedItem {
  active: boolean;
}

export interface ShownNavSection {
  group: NavGroup;
  items: ShownNavItem[];
}

export function useNavSections(): {
  sections: ShownNavSection[];
  active: ShownNavItem | null;
  pathname: string;
} {
  const user = useCurrentUser();
  const cfg = useUiConfig();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  return useMemo(() => {
    const arranged = arrangeNav(parseNavLayout(cfg.UI_NAV_LAYOUT));
    const activeId = navItemFor(pathname)?.id ?? null;
    let active: ShownNavItem | null = null;
    const sections = NAV_GROUPS.map((group) => {
      const items = arranged[group.id]
        .filter((i) => !i.hidden && canOpen(user, i.to))
        .map((i) => {
          const shown = { ...i, active: i.id === activeId };
          if (shown.active) active = shown;
          return shown;
        });
      return { group, items };
    }).filter((s) => s.items.length > 0);
    return { sections, active, pathname };
  }, [cfg.UI_NAV_LAYOUT, user, pathname]);
}
