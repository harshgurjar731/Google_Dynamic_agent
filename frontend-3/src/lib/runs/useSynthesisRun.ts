/**
 * Tool and activity synthesis as a background run, for the dialog that starts it. While the
 * dialog is open it reports the outcome itself; once closed, the run carries on and the
 * global toast reports it.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { runsApi, type Placement } from "@/api/runs";
import type { TrackedRun } from "@/stores/runs";

import { focusRun, trackStartedRun } from "./connections";
import { useRunningSynthesisId, type SynthesisPurpose } from "./synthesis";
import { useTrackedRun } from "./useRun";

export function useSynthesisRun(
  purpose: SynthesisPurpose,
  {
    watching = true,
    onFinished,
    adopt = false,
  }: {
    watching?: boolean;
    onFinished?: (run: TrackedRun, watching: boolean) => void;
    adopt?: boolean;
  } = {},
) {
  const [runId, setRunId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const running = useRunningSynthesisId(purpose, adopt && !runId);
  const run = useTrackedRun(runId);
  const reported = useRef<Set<string>>(new Set());
  const finishedRef = useRef(onFinished);
  finishedRef.current = onFinished;
  const watchingRef = useRef(watching);
  watchingRef.current = watching;

  useEffect(() => {
    if (adopt && !runId && running) setRunId(running);
  }, [adopt, runId, running]);

  useEffect(() => {
    if (!runId || !watching) return;
    return focusRun(runId);
  }, [runId, watching]);

  useEffect(() => {
    if (!run || run.status === "running" || reported.current.has(run.id)) return;
    reported.current.add(run.id);
    finishedRef.current?.(run, watchingRef.current);
  }, [run]);

  const start = useCallback(
    async (task: string, placement?: Placement | null) => {
      setStarting(true);
      try {
        const started = await runsApi.startSynthesis(task, purpose, placement ?? null);
        trackStartedRun(started, { seen: true });
        setRunId(started.id);
        return started;
      } catch (e) {
        toast.error(`Could not start synthesis: ${errorMessage(e)}`);
        return null;
      } finally {
        setStarting(false);
      }
    },
    [purpose],
  );

  const clear = useCallback(() => setRunId(null), []);
  const attach = useCallback((id: string) => setRunId(id), []);

  return { run, start, clear, attach, starting, busy: starting || run?.status === "running" };
}
