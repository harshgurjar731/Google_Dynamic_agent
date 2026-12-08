/**
 * The app-level watcher for workflow executions: polls each watched run until it ends and
 * announces the outcome, polls the review inbox and announces new reviews, and raises desktop
 * notifications when the tab is in the background. The run whose page is open is not announced.
 */
import { useCallback, useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { useRouter, useRouterState } from "@tanstack/react-router";
import { toast } from "sonner";

import { executionsApi } from "@/api";
import { reviewsApi, type ReviewItem } from "@/api/knowledge";
import { QK } from "@/api/queryKeys";
import { failedStepOf } from "@/components/workflows/live/runModel";
import { useCan } from "@/lib/auth";
import { executionStatusIdentity } from "@/lib/status";
import { useExecutionWatch, type AppNotification } from "@/stores/executionWatch";

const TERMINAL = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
  "TERMINATED",
  "TIMED_OUT",
  "CONTINUED_AS_NEW",
]);

export function desktopNotify(title: string, body?: string): void {
  try {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    if (Notification.permission !== "granted" || document.visibilityState !== "hidden") return;
    new Notification(title, body ? { body } : {});
  } catch {
    /* ignore */
  }
}

function executionPath(n: Pick<AppNotification, "workflow_name" | "execution_id">): string {
  if (!n.workflow_name) return "/workflows";
  const base = `/workflows/${encodeURIComponent(n.workflow_name)}/execute`;
  return n.execution_id ? `${base}?execution=${encodeURIComponent(n.execution_id)}` : base;
}

export function useOpenNotification(): (n: AppNotification) => void {
  const router = useRouter();
  return useCallback(
    (n: AppNotification) => {
      if (n.kind === "review") {
        router.history.push(
          n.review_id ? `/reviews?review=${encodeURIComponent(n.review_id)}` : "/reviews",
        );
      } else {
        router.history.push(executionPath(n));
      }
    },
    [router],
  );
}

function reviewNotification(r: ReviewItem): Omit<AppNotification, "created_at" | "read"> {
  return {
    id: `review:${r.id}`,
    kind: "review",
    title: `Review needed: ${r.title || r.step_id}`,
    body: r.workflow_name ? `${r.workflow_name} is waiting at step ${r.step_id}.` : undefined,
    workflow_name: r.workflow_name ?? undefined,
    execution_id: r.execution_id,
    review_id: String(r.id),
    step_id: r.step_id,
  };
}

function useOpenExecutionId(): string | null {
  const search = useRouterState({ select: (s) => s.location.search as Record<string, unknown> });
  const value = search["execution"];
  return typeof value === "string" ? value : null;
}

export function ExecutionWatcher() {
  const can = useCan();
  const canRun = can("workflows.view", "workflows.run");
  const canReview = can("reviews.view");
  const watched = useExecutionWatch((s) => s.watched);
  const openExecution = useOpenExecutionId();
  const openRef = useRef(openExecution);
  openRef.current = openExecution;
  const openNotification = useOpenNotification();

  const active = watched.filter((w) => !TERMINAL.has(String(w.status).toUpperCase()));

  useEffect(() => {
    if (!canRun || !active.length) return;
    let stopped = false;
    const tick = async () => {
      for (const w of active) {
        try {
          const detail = await executionsApi.get(w.execution_id, true);
          const status = String(detail.status).toUpperCase();
          if (!TERMINAL.has(status)) continue;
          const store = useExecutionWatch.getState();
          store.settle(w.execution_id, status);
          if (openRef.current === w.execution_id) continue;
          const failed = status !== "COMPLETED";
          const step = failed ? failedStepOf(detail) : null;
          const label = executionStatusIdentity(status).label.toLowerCase();
          const title = `${w.workflow_name} ${failed ? label : "completed"}`;
          const body = failed
            ? step
              ? `Stopped at step ${step}.`
              : (detail.error ?? undefined)
            : undefined;
          const isNew = store.notify({
            id: `exec:${w.execution_id}:${status}`,
            kind: failed ? "failed" : "completed",
            title,
            body: body ?? undefined,
            workflow_name: w.workflow_name,
            execution_id: w.execution_id,
          });
          if (isNew) {
            const n = {
              workflow_name: w.workflow_name,
              execution_id: w.execution_id,
            } as AppNotification;
            const action = {
              label: "Open",
              onClick: () => openNotification({ ...n, kind: failed ? "failed" : "completed" }),
            };
            if (failed) toast.error(title, { description: body, action });
            else toast.success(title, { action });
            desktopNotify(title, body);
          }
        } catch {
          /* try again next tick */
        }
        if (stopped) return;
      }
    };
    void tick();
    const t = setInterval(() => void tick(), 5000);
    return () => {
      stopped = true;
      clearInterval(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canRun, active.map((a) => a.execution_id).join(","), openNotification]);

  const { data: reviews } = useQuery({
    queryKey: QK.reviews("pending"),
    queryFn: () => reviewsApi.list("pending"),
    enabled: canReview,
    refetchInterval: 15_000,
  });

  useEffect(() => {
    if (!reviews) return;
    const store = useExecutionWatch.getState();
    // A review decided elsewhere makes its announcement stale.
    const pendingIds = new Set(reviews.map((r) => `review:${r.id}`));
    for (const n of store.notifications) {
      if (n.kind === "review" && !n.read && !pendingIds.has(n.id)) store.markRead(n.id);
    }
    const fresh = reviews.filter((r) => store.announceReview(String(r.id)));
    for (const r of fresh) store.notify(reviewNotification(r));
    if (fresh.length === 1) {
      const n = reviewNotification(fresh[0]!);
      toast(n.title, {
        description: n.body,
        action: { label: "Review", onClick: () => openNotification(n as AppNotification) },
      });
      desktopNotify(n.title, n.body);
    } else if (fresh.length > 1) {
      toast(`${fresh.length} workflow steps are waiting for a review`, {
        action: {
          label: "Open",
          onClick: () => openNotification({ kind: "review" } as AppNotification),
        },
      });
      desktopNotify(`${fresh.length} workflow steps are waiting for a review`);
    }
  }, [reviews, openNotification]);

  return null;
}
