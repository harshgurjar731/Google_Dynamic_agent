/**
 * Joins the execution's reported steps with the definition's full step list, so the page can show
 * the whole workflow (done, running, waiting for a person, failed, still to come) and say where a
 * failure happened. A run that has ended cannot have a step still going; steps the definition does
 * not know are still reported; a failed run whose failure no step carries is pinned on the step it
 * stopped at.
 */
import type { ExecutionDetail, ExecutionStep, WorkflowDefinition, WorkflowStep } from "@/types";

export type StepState =
  "pending" | "running" | "waiting" | "completed" | "failed" | "skipped" | "cancelled";

export interface LiveStep {
  id: string;
  type: string;
  description?: string | null | undefined;
  state: StepState;
  reported: ExecutionStep | null;
  definition: WorkflowStep | null;
  error?: string | null | undefined;
  durationMs?: number | null | undefined;
  startedAt?: string | null | undefined;
}

export interface LiveRun {
  status: string;
  steps: LiveStep[];
  done: number;
  total: number;
  failedStep: LiveStep | null;
  waiting: LiveStep | null;
  error: string | null;
  terminal: boolean;
}

const FAILED = new Set(["FAILED", "TIMED_OUT"]);
const TERMINAL = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
  "TERMINATED",
  "TIMED_OUT",
  "CONTINUED_AS_NEW",
]);

export function isFailedStatus(status: string | null | undefined): boolean {
  return FAILED.has(String(status ?? "").toUpperCase());
}

export function isTerminalStatus(status: string | null | undefined): boolean {
  return TERMINAL.has(String(status ?? "").toUpperCase());
}

/** Breadth-first from the entry, with unreachable steps appended. */
export function orderedSteps(
  def: Pick<WorkflowDefinition, "steps" | "entry_step"> | null | undefined,
): WorkflowStep[] {
  const steps = def?.steps ?? [];
  if (!steps.length) return [];
  const byId = new Map(steps.map((s) => [s.id, s]));
  const start = def?.entry_step && byId.has(def.entry_step) ? def.entry_step : steps[0]!.id;
  const out: WorkflowStep[] = [];
  const seen = new Set<string>();
  const queue = [start];
  while (queue.length) {
    const id = queue.shift()!;
    if (seen.has(id)) continue;
    const s = byId.get(id);
    if (!s) continue;
    seen.add(id);
    out.push(s);
    const nexts = [...(s.next_steps ?? [])];
    if (s.type === "condition") {
      for (const k of ["true_step", "false_step"]) {
        const v = s.config?.[k];
        if (typeof v === "string") nexts.push(v);
      }
    }
    queue.push(...nexts.filter((n) => !seen.has(n)));
  }
  for (const s of steps) if (!seen.has(s.id)) out.push(s);
  return out;
}

/** The definition step id a reported step belongs to (activity names may carry prefixes). */
export function definitionIdFor(reported: ExecutionStep, ids: Set<string>): string {
  if (ids.has(reported.step_id)) return reported.step_id;
  const name = reported.name ?? "";
  if (ids.has(name)) return name;
  for (const id of ids)
    if (reported.step_id.endsWith(`_${id}`) || reported.step_id.endsWith(`:${id}`)) return id;
  return reported.step_id;
}

export function stateOf(status: string | null | undefined, runTerminal: boolean): StepState {
  const s = String(status ?? "").toLowerCase();
  if (["completed", "succeeded", "success", "done", "ok"].includes(s)) return "completed";
  if (["failed", "error", "timed_out", "timeout"].includes(s)) return "failed";
  if (["waiting", "waiting_review", "pending_review", "paused", "awaiting_review"].includes(s))
    return runTerminal ? "cancelled" : "waiting";
  if (["skipped"].includes(s)) return "skipped";
  if (["cancelled", "canceled", "terminated"].includes(s)) return "cancelled";
  if (["running", "started", "scheduled", "in_progress", "retrying"].includes(s))
    return runTerminal ? "cancelled" : "running";
  return "pending";
}

export function summariseError(error: unknown): string {
  if (!error) return "";
  let text = typeof error === "string" ? error : JSON.stringify(error);
  const m = /(?:ApplicationError|Exception|Error):\s*(.+)/.exec(text);
  if (m?.[1]) text = m[1];
  text = text.replace(/\s+/g, " ").trim();
  return text.length > 300 ? `${text.slice(0, 299)}…` : text;
}

export function buildLiveRun(
  detail: ExecutionDetail | null | undefined,
  def: WorkflowDefinition | null | undefined,
): LiveRun {
  const status = String(detail?.status ?? "PENDING").toUpperCase();
  const terminal = isTerminalStatus(status);
  const ordered = orderedSteps(def);
  const ids = new Set(ordered.map((s) => s.id));
  const reportedBy = new Map<string, ExecutionStep>();
  for (const r of detail?.steps ?? []) {
    const id = definitionIdFor(r, ids);
    const prev = reportedBy.get(id);
    // Keep the latest attempt.
    if (!prev || (r.attempt ?? 0) >= (prev.attempt ?? 0)) reportedBy.set(id, r);
  }
  const steps: LiveStep[] = ordered.map((d) => {
    const r = reportedBy.get(d.id) ?? null;
    return {
      id: d.id,
      type: d.type,
      description: d.description,
      state: r ? stateOf(r.status, terminal) : "pending",
      reported: r,
      definition: d,
      error: r?.error ? summariseError(r.error) : null,
      durationMs: r?.duration_ms ?? null,
      startedAt: r?.started_at ?? null,
    };
  });
  for (const [id, r] of reportedBy) {
    if (ids.has(id)) continue;
    steps.push({
      id,
      type: r.type ?? r.activity_type ?? "step",
      state: stateOf(r.status, terminal),
      reported: r,
      definition: null,
      error: r.error ? summariseError(r.error) : null,
      durationMs: r.duration_ms ?? null,
      startedAt: r.started_at ?? null,
    });
  }
  // Pending steps after a terminal run never ran.
  if (terminal)
    for (const s of steps) if (s.state === "pending" && status !== "COMPLETED") s.state = "skipped";

  let failedStep = steps.find((s) => s.state === "failed") ?? null;
  const runError = detail?.error ? summariseError(detail.error) : null;
  if (!failedStep && isFailedStatus(status)) {
    const lastTouched = [...steps].reverse().find((s) => s.reported);
    const pin =
      lastTouched && lastTouched.state !== "completed"
        ? lastTouched
        : steps.find((s) => s.state === "skipped");
    if (pin) {
      pin.state = "failed";
      pin.error = pin.error ?? runError;
      failedStep = pin;
    }
  }
  const done = steps.filter((s) => s.state === "completed" || s.state === "skipped").length;
  return {
    status,
    steps,
    done,
    total: steps.length,
    failedStep,
    waiting: steps.find((s) => s.state === "waiting") ?? null,
    error: runError,
    terminal,
  };
}

/** The id of the step a failed execution stopped at, for notifications. */
export function failedStepOf(detail: ExecutionDetail | null | undefined): string | null {
  if (!detail) return null;
  const s = (detail.steps ?? []).find((x) => stateOf(x.status, true) === "failed");
  return s ? (s.name ?? s.step_id) : null;
}
