/**
 * Hooks for pages that show a background run. A page never owns the stream; it folds the
 * run's event log into its own view state, so opening mid-run, after a reload, or long
 * after the end all give the same timeline.
 */
import { useEffect, useRef, useState } from "react";

import { useRunLogVersion, useRunsStore, type TrackedRun } from "@/stores/runs";

import { ensureRun, focusRun, getRunLog, type RunEvent } from "./connections";

export function useTrackedRun(id: string | null | undefined): TrackedRun | null {
  return useRunsStore((s) => (id ? (s.runs[id] ?? null) : null));
}

/** Applies only the events added since the last render; resets when the log shrinks or the id changes. */
export function useRunReducer<S>(
  id: string | null | undefined,
  reduce: (state: S, ev: RunEvent) => S,
  init: () => S,
): S {
  // Subscribing to the version re-renders this hook's consumer when new events arrive.
  useRunLogVersion((s) => (id ? (s.versions[id] ?? 0) : 0));
  const ref = useRef<{ id: string | null | undefined; applied: number; state: S } | null>(null);
  if (ref.current === null) ref.current = { id, applied: 0, state: init() };

  if (ref.current.id !== id) ref.current = { id, applied: 0, state: init() };
  if (id) {
    const events = getRunLog(id).events;
    if (events.length < ref.current.applied) ref.current = { id, applied: 0, state: init() };
    let state = ref.current.state;
    for (let i = ref.current.applied; i < events.length; i++) state = reduce(state, events[i]!);
    ref.current.state = state;
    ref.current.applied = events.length;
  }
  return ref.current.state;
}

export function useRunView(id: string | null | undefined): {
  run: TrackedRun | null;
  missing: boolean;
} {
  const run = useTrackedRun(id);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    if (!id) return;
    return focusRun(id);
  }, [id]);

  useEffect(() => {
    if (!id) return;
    let alive = true;
    setMissing(false);
    void ensureRun(id).then((r) => {
      if (alive && !r && !useRunsStore.getState().runs[id]) setMissing(true);
    });
    return () => {
      alive = false;
    };
  }, [id]);

  useEffect(() => {
    if (id && run && run.status !== "running" && !run.seen) useRunsStore.getState().markSeen(id);
  }, [id, run]);

  return { run, missing };
}

/** Milliseconds since `since`, ticking every second while live. */
export function useElapsed(
  since: string | number | null | undefined,
  live: boolean,
  until?: string | number | null,
): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [live]);
  const start = since ? new Date(since).getTime() : NaN;
  const end = !live && until ? new Date(until).getTime() : now;
  return Number.isFinite(start) ? Math.max(0, end - start) : 0;
}
