/**
 * Tells synthesis runs apart (fresh versus rebuild) and routes "open this run" requests to the
 * page that shows it. A rebuild belongs to the tool's detail page, not the list's Synthesize dialog.
 */
import { useEffect, useMemo } from "react";

import type { BackgroundRun } from "@/api/runs";
import { useRunsStore, useRunUiStore, type TrackedRun } from "@/stores/runs";

export const SYNTHESIS_KINDS = ["tool_synthesis", "activity_synthesis"] as const;
export type SynthesisPurpose = "tool" | "activity";

export function synthesisKind(purpose: SynthesisPurpose): (typeof SYNTHESIS_KINDS)[number] {
  return purpose === "activity" ? "activity_synthesis" : "tool_synthesis";
}

/** Must match the backend's run title. */
export const REBUILD_TITLE = /^Rebuild (.+) \(v[^)]*\) from a failure$/;

export function isRebuildRun(run: Pick<BackgroundRun, "title" | "request">): boolean {
  return (
    (run.request as { mode?: string } | null | undefined)?.mode === "rebuild" ||
    REBUILD_TITLE.test(run.title ?? "")
  );
}

export function rebuildToolId(run: Pick<BackgroundRun, "request">): string | null {
  const id = (run.request as { tool_id?: unknown } | null | undefined)?.tool_id;
  return id ? String(id) : null;
}

export function rebuildToolName(run: Pick<BackgroundRun, "title">): string | null {
  return REBUILD_TITLE.exec(run.title ?? "")?.[1] ?? null;
}

export function synthesisTask(run: Pick<BackgroundRun, "request" | "title">): string {
  const task = (run.request as { task?: unknown } | null | undefined)?.task;
  return task ? String(task) : run.title;
}

/** The newest running non-rebuild synthesis of a purpose. */
export function useRunningSynthesisId(purpose: SynthesisPurpose, enabled = true): string | null {
  const runs = useRunsStore((s) => s.runs);
  return useMemo(() => {
    if (!enabled) return null;
    const kind = synthesisKind(purpose);
    const list = Object.values(runs)
      .filter((r) => r.kind === kind && r.status === "running" && !isRebuildRun(r))
      .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
    return list[0]?.id ?? null;
  }, [runs, purpose, enabled]);
}

export function isRebuildOf(
  run: TrackedRun,
  tool: { id?: string | number; name?: string },
): boolean {
  if (!isRebuildRun(run)) return false;
  const id = rebuildToolId(run);
  if (id && tool.id !== undefined && id === String(tool.id)) return true;
  const name = rebuildToolName(run);
  return !!name && name === tool.name;
}

export function useRunningRebuild(
  tool: { id?: string | number; name?: string } | null | undefined,
): TrackedRun | null {
  const runs = useRunsStore((s) => s.runs);
  return useMemo(() => {
    if (!tool) return null;
    return Object.values(runs).find((r) => r.status === "running" && isRebuildOf(r, tool)) ?? null;
  }, [runs, tool]);
}

/** Takes the store's openRequest when this page accepts it, and opens it. */
export function useRunOpenRequest(
  accepts: (run: TrackedRun) => boolean,
  open: (run: TrackedRun) => void,
): void {
  const request = useRunUiStore((s) => s.openRequest);
  const runs = useRunsStore((s) => s.runs);
  useEffect(() => {
    if (!request) return;
    const run = runs[request.id];
    if (!run || !accepts(run)) return;
    useRunUiStore.getState().clearOpenRequest();
    useRunsStore.getState().markSeen(run.id);
    open(run);
  }, [request, runs, accepts, open]);
}

/** Running synthesis runs that are neither focused nor dismissed, oldest first. */
export function useRunNotices(): TrackedRun[] {
  const runs = useRunsStore((s) => s.runs);
  const focused = useRunUiStore((s) => s.focused);
  const dismissed = useRunUiStore((s) => s.dismissed);
  return useMemo(
    () =>
      Object.values(runs)
        .filter(
          (r) =>
            (SYNTHESIS_KINDS as readonly string[]).includes(r.kind) &&
            r.status === "running" &&
            !focused[r.id] &&
            !dismissed[r.id],
        )
        .sort((a, b) => (a.created_at ?? "").localeCompare(b.created_at ?? "")),
    [runs, focused, dismissed],
  );
}
