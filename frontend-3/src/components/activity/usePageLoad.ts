/**
 * Tracks the burst of page-data fetches (React Query) so loaders can show a real percentage.
 * Cache events can fire while another component renders, so the store is updated after the render.
 */
import { useEffect } from "react";
import { useQueryClient, type Query } from "@tanstack/react-query";
import { create } from "zustand";

interface PageLoadState {
  /** Query hashes fetching in the current burst. */
  pending: Record<string, string>;
  /** How many fetched in this burst (done + pending). */
  total: number;
  done: number;
  set: (pending: Record<string, string>, total: number, done: number) => void;
}

export const usePageLoadStore = create<PageLoadState>((set) => ({
  pending: {},
  total: 0,
  done: 0,
  set: (pending, total, done) => set({ pending, total, done }),
}));

export function usePageLoad() {
  return usePageLoadStore();
}

export function isLoading(s: Pick<PageLoadState, "pending">): boolean {
  return Object.keys(s.pending).length > 0;
}

export function loadPercent(s: Pick<PageLoadState, "total" | "done">): number | null {
  if (!s.total) return null;
  return Math.round((s.done / s.total) * 100);
}

/** Polling queries (refetchInterval) never count as page loading. */
function polls(q: Query): boolean {
  const opts = q.options as { refetchInterval?: unknown };
  return !!opts.refetchInterval && q.state.dataUpdateCount > 0;
}

function label(q: Query): string {
  const key = q.queryKey;
  return Array.isArray(key) ? key.filter((k) => typeof k === "string").join(" ") : String(key);
}

/** Subscribes to the query cache. Mounted once (TopProgressBar). */
export function usePageLoadTracking(): void {
  const qc = useQueryClient();
  useEffect(() => {
    const cache = qc.getQueryCache();
    let pending: Record<string, string> = {};
    let total = 0;
    let done = 0;
    let scheduled = false;
    const flush = () => {
      scheduled = false;
      usePageLoadStore.getState().set({ ...pending }, total, done);
    };
    const schedule = () => {
      if (scheduled) return;
      scheduled = true;
      queueMicrotask(() => setTimeout(flush, 0));
    };
    const unsubscribe = cache.subscribe((event) => {
      const q = event.query as Query;
      const fetching = q.state.fetchStatus === "fetching";
      const hash = q.queryHash;
      if (fetching && !pending[hash] && !polls(q)) {
        if (!Object.keys(pending).length) {
          total = 0;
          done = 0;
        }
        pending[hash] = label(q);
        total += 1;
        schedule();
      } else if (!fetching && pending[hash]) {
        const next = { ...pending };
        delete next[hash];
        pending = next;
        done += 1;
        schedule();
      } else if (event.type === "removed" && pending[hash]) {
        const next = { ...pending };
        delete next[hash];
        pending = next;
        done += 1;
        schedule();
      }
    });
    return unsubscribe;
  }, [qc]);
}
