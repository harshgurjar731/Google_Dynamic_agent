/**
 * The workflow runs this browser started or opened, and their notifications.
 * Persisted so a reload keeps watching and never announces the same review twice.
 * Polling is done by components/runs/ExecutionWatcher.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

export const MAX_WATCHED = 40;
export const MAX_NOTIFICATIONS = 50;
const MAX_ANNOUNCED = 200;

export interface WatchedExecution {
  execution_id: string;
  workflow_name: string;
  status: string;
  started_at: string;
  finished_at?: string | null | undefined;
}

export interface AppNotification {
  id: string;
  kind: "review" | "completed" | "failed";
  title: string;
  body?: string | undefined;
  workflow_name?: string | undefined;
  execution_id?: string | undefined;
  review_id?: string | undefined;
  step_id?: string | undefined;
  created_at: string;
  read: boolean;
}

interface ExecutionWatchState {
  watched: WatchedExecution[];
  notifications: AppNotification[];
  announcedReviews: string[];
  watch: (e: WatchedExecution) => void;
  settle: (executionId: string, status: string) => void;
  unwatch: (executionId: string) => void;
  notify: (
    n: Omit<AppNotification, "created_at" | "read"> &
      Partial<Pick<AppNotification, "created_at" | "read">>,
  ) => boolean;
  markRead: (id: string) => void;
  markAllRead: () => void;
  markExecutionRead: (executionId: string, kind?: AppNotification["kind"]) => void;
  clear: () => void;
  announceReview: (reviewId: string) => boolean;
}

export const useExecutionWatch = create<ExecutionWatchState>()(
  persist(
    (set, get) => ({
      watched: [],
      notifications: [],
      announcedReviews: [],
      watch: (e) => {
        const existing = get().watched.find((w) => w.execution_id === e.execution_id);
        if (existing && existing.status === e.status) return;
        set((s) => ({
          watched: [
            { ...existing, ...e },
            ...s.watched.filter((w) => w.execution_id !== e.execution_id),
          ].slice(0, MAX_WATCHED),
        }));
      },
      settle: (executionId, status) =>
        set((s) => ({
          watched: s.watched.map((w) =>
            w.execution_id === executionId
              ? { ...w, status, finished_at: w.finished_at ?? new Date().toISOString() }
              : w,
          ),
        })),
      unwatch: (executionId) =>
        set((s) => ({ watched: s.watched.filter((w) => w.execution_id !== executionId) })),
      notify: (n) => {
        if (get().notifications.some((x) => x.id === n.id)) return false;
        const full: AppNotification = { created_at: new Date().toISOString(), read: false, ...n };
        set((s) => ({ notifications: [full, ...s.notifications].slice(0, MAX_NOTIFICATIONS) }));
        return true;
      },
      markRead: (id) =>
        set((s) => ({
          notifications: s.notifications.map((n) => (n.id === id ? { ...n, read: true } : n)),
        })),
      markAllRead: () =>
        set((s) => ({ notifications: s.notifications.map((n) => ({ ...n, read: true })) })),
      markExecutionRead: (executionId, kind) =>
        set((s) => ({
          notifications: s.notifications.map((n) =>
            n.execution_id === executionId && (!kind || n.kind === kind) ? { ...n, read: true } : n,
          ),
        })),
      clear: () => set({ notifications: [] }),
      announceReview: (reviewId) => {
        if (get().announcedReviews.includes(reviewId)) return false;
        set((s) => ({ announcedReviews: [...s.announcedReviews, reviewId].slice(-MAX_ANNOUNCED) }));
        return true;
      },
    }),
    { name: "workflow-execution-watch", version: 1 },
  ),
);
