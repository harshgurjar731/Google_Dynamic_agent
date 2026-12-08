/** Which runs a page already shows questions for (the global host skips them), and a run's open question. */
import { useEffect, useSyncExternalStore } from "react";

import { getRunLog } from "./connections";

const hosted = new Map<string, number>();
const listeners = new Set<() => void>();
let version = 0;

function emit(): void {
  version += 1;
  listeners.forEach((l) => l());
}

export function useHostRunQuestions(id: string | null | undefined): void {
  useEffect(() => {
    if (!id) return;
    hosted.set(id, (hosted.get(id) ?? 0) + 1);
    emit();
    return () => {
      const n = (hosted.get(id) ?? 1) - 1;
      if (n > 0) hosted.set(id, n);
      else hosted.delete(id);
      emit();
    };
  }, [id]);
}

export function useHostedVersion(): number {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => version,
    () => 0,
  );
}

export function isHosted(id: string): boolean {
  return (hosted.get(id) ?? 0) > 0;
}

export interface PendingQuestion {
  id: string;
  kind: string;
  options: string[];
  default?: string | undefined;
  deadline?: string | number | undefined;
  data: Record<string, unknown>;
}

/** The first open question in the run log, or null. */
export function pendingQuestion(id: string): PendingQuestion | null {
  const open = new Map<string, PendingQuestion>();
  for (const ev of getRunLog(id).events) {
    const d = (ev.data ?? {}) as Record<string, unknown>;
    if (ev.type === "decision_required") {
      const qid = String(d["id"] ?? "");
      open.set(qid, {
        id: qid,
        kind: String(d["kind"] ?? ""),
        options: Array.isArray(d["options"]) ? (d["options"] as string[]) : [],
        default: d["default"] as string | undefined,
        deadline: d["deadline"] as string | number | undefined,
        data: d,
      });
    } else if (ev.type === "decision_made") {
      open.delete(String(d["id"] ?? ""));
    } else if (ev.type === "run_end") {
      return null;
    }
  }
  return open.values().next().value ?? null;
}
