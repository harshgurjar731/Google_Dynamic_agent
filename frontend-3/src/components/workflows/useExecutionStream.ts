/**
 * One live connection to a workflow execution's progress, shared by the run progress, the result
 * and the details on the execute page. Streams `/stream` (execution_update, workflow_event, log,
 * done) and falls back to polling when the stream drops. Temporal runs report live steps from
 * workflow events, not the trace.
 */
import { useEffect, useRef, useState } from "react";

import { executionsApi } from "@/api";
import { createSSEStream, type LiveState } from "@/api/sse";
import type { ExecutionDetail, ExecutionStep, LogLine } from "@/types";

import { isTerminalStatus } from "./live/runModel";

export interface ExecutionMonitorState {
  detail: ExecutionDetail | null;
  status: string | null;
  steps: ExecutionStep[];
  result: unknown;
  error: string | null;
  live: LiveState;
  logs: LogLine[];
  events: Array<Record<string, unknown>>;
  done: boolean;
}

const INITIAL: ExecutionMonitorState = {
  detail: null,
  status: null,
  steps: [],
  result: undefined,
  error: null,
  live: "idle",
  logs: [],
  events: [],
  done: false,
};

function fromDetail(s: ExecutionMonitorState, d: ExecutionDetail): ExecutionMonitorState {
  return {
    ...s,
    detail: d,
    status: String(d.status),
    steps: d.steps ?? s.steps,
    result: d.result !== undefined ? d.result : s.result,
    error: d.error ?? (isTerminalStatus(String(d.status)) ? s.error : null),
    done: isTerminalStatus(String(d.status)),
  };
}

export function useExecutionStream(
  executionId: string | null | undefined,
): ExecutionMonitorState & { refresh: () => void } {
  const [state, setState] = useState<ExecutionMonitorState>(INITIAL);
  const [tick, setTick] = useState(0);
  const doneRef = useRef(false);

  useEffect(() => {
    setState(INITIAL);
    doneRef.current = false;
    if (!executionId) return;
    let alive = true;
    let poll: ReturnType<typeof setInterval> | null = null;

    const fetchOnce = async () => {
      try {
        const d = await executionsApi.get(executionId, true);
        if (!alive) return;
        setState((s) => fromDetail(s, d));
        if (isTerminalStatus(String(d.status))) {
          doneRef.current = true;
          if (poll) clearInterval(poll);
        }
      } catch (e) {
        if (alive)
          setState((s) => ({
            ...s,
            error: s.error ?? (e instanceof Error ? e.message : String(e)),
          }));
      }
    };

    const startPolling = () => {
      if (poll || doneRef.current) return;
      poll = setInterval(() => void fetchOnce(), 2500);
    };

    void fetchOnce();
    setState((s) => ({ ...s, live: "connecting" }));
    const stop = createSSEStream(executionsApi.streamUrl(executionId), {
      onOpen: () => alive && setState((s) => ({ ...s, live: "live" })),
      onEvent: (ev) => {
        if (!alive) return;
        let data: unknown = ev.data;
        try {
          data = JSON.parse(ev.data);
        } catch {
          /* plain text */
        }
        if (ev.type === "execution_update" && data && typeof data === "object") {
          setState((s) => fromDetail(s, data as ExecutionDetail));
        } else if (ev.type === "workflow_event" && data && typeof data === "object") {
          setState((s) => ({
            ...s,
            events: [...s.events, data as Record<string, unknown>].slice(-500),
          }));
        } else if (ev.type === "log" && data && typeof data === "object") {
          const lines = ((data as { lines?: LogLine[] }).lines ?? []) as LogLine[];
          if (lines.length) setState((s) => ({ ...s, logs: [...s.logs, ...lines].slice(-2000) }));
        } else if (ev.type === "error") {
          const msg =
            data && typeof data === "object"
              ? String((data as { message?: unknown }).message ?? "")
              : String(data);
          setState((s) => ({ ...s, error: msg || s.error }));
        } else if (ev.type === "done") {
          doneRef.current = true;
          void fetchOnce();
          setState((s) => ({ ...s, done: true, live: "closed" }));
        }
      },
      onDone: () => {
        if (!alive) return;
        setState((s) => ({ ...s, live: doneRef.current ? "closed" : "disconnected" }));
        if (!doneRef.current) startPolling();
      },
      onError: () => {
        if (!alive) return;
        setState((s) => ({ ...s, live: "disconnected" }));
        startPolling();
      },
    });
    return () => {
      alive = false;
      stop();
      if (poll) clearInterval(poll);
    };
  }, [executionId, tick]);

  return { ...state, refresh: () => setTick((t) => t + 1) };
}
