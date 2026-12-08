/**
 * What the header's breadcrumb says after the page's menu item. Pages set crumbs for what they
 * show (an agent's name, a trace); otherwise `routeCrumbs` names the route, never a raw path
 * segment or a full id. A workflow's name is shown as written: it is an identifier.
 */
import { useEffect } from "react";
import { create } from "zustand";

import { navItemFor } from "./nav-items";

export interface Crumb {
  label: string;
  to?: string | undefined;
}

interface PageCrumbState {
  path: string | null;
  crumbs: Crumb[] | null;
  set: (path: string, crumbs: Crumb[] | null) => void;
}

export const usePageCrumbStore = create<PageCrumbState>((set) => ({
  path: null,
  crumbs: null,
  set: (path, crumbs) => set({ path, crumbs }),
}));

function currentPath(): string {
  return typeof window === "undefined" ? "" : window.location.pathname;
}

/** Sets crumbs while the calling component is mounted. */
export function usePageCrumbs(crumbs: Crumb[] | null | undefined): void {
  const key = JSON.stringify(crumbs ?? null);
  useEffect(() => {
    const path = currentPath();
    usePageCrumbStore.getState().set(path, crumbs ?? null);
    return () => {
      const s = usePageCrumbStore.getState();
      if (s.path === path) s.set(path, null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
}

/** Imperative setter for pages that learn their crumbs late. */
export function usePageSetCrumbs(): (crumbs: Crumb[] | null) => void {
  return (crumbs) => usePageCrumbStore.getState().set(currentPath(), crumbs);
}

const ID_RE = /^([0-9a-f]{8}-[0-9a-f]{4}-|[0-9a-f]{16,}$|\d{3,}$|[A-Za-z0-9_-]{24,}$)/i;

export function looksLikeId(segment: string): boolean {
  return ID_RE.test(segment);
}

export function decode(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

const WORDS: Record<string, string> = {
  new: "New",
  edit: "Edit",
  execute: "Run",
  run: "Run",
  plan: "Plan with AI",
  builder: "Builder",
  history: "History",
  versions: "Versions",
  revisions: "Revisions",
  settings: "Settings",
  traces: "Traces",
  activities: "Activities",
  chat: "Chat",
  graph: "Graph",
  documents: "Documents",
  deployments: "Deployments",
};

export function word(segment: string): string {
  const w = WORDS[segment.toLowerCase()];
  if (w) return w;
  const s = decode(segment).replace(/[-_]+/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function shortId(segment: string): string {
  const s = decode(segment);
  return s.length > 10 ? `${s.slice(0, 8)}…` : s;
}

/** Default crumbs for the part of `pathname` after its menu item. */
export function routeCrumbs(pathname: string): Crumb[] {
  const item = navItemFor(pathname);
  const rest = item && item.to !== "/" ? pathname.slice(item.to.length) : pathname;
  const segments = rest.split("/").filter(Boolean);
  const out: Crumb[] = [];
  let href = item && item.to !== "/" ? item.to : "";
  segments.forEach((seg, i) => {
    href += `/${seg}`;
    const parent = (i === 0 ? item?.id : segments[i - 1]) ?? "";
    const isWorkflowName = parent === "workflows" && !(seg in WORDS);
    const label = isWorkflowName ? decode(seg) : looksLikeId(seg) ? shortId(seg) : word(seg);
    out.push({ label, to: i < segments.length - 1 ? href : undefined });
  });
  return out;
}
