/** Display metadata for background runs: label and icon per kind and status, output names, opening a run. */
import { useCallback } from "react";
import { useRouter } from "@tanstack/react-router";
import {
  Bot,
  CheckCircle2,
  CircleSlash,
  FlaskConical,
  Loader2,
  PauseCircle,
  ShieldCheck,
  Sparkles,
  Wand2,
  Workflow,
  Wrench,
  XCircle,
  Zap,
  type LucideIcon,
} from "lucide-react";

import type { BackgroundRun } from "@/api/runs";
import { useRunUiStore } from "@/stores/runs";

export const RUN_KIND_META: Record<string, { label: string; icon: LucideIcon }> = {
  workflow_plan: { label: "Workflow plan", icon: Workflow },
  agent: { label: "Agent design", icon: Bot },
  tool_synthesis: { label: "Tool synthesis", icon: Wrench },
  activity_synthesis: { label: "Activity synthesis", icon: Zap },
  workflow_refine: { label: "Workflow refinement", icon: Wand2 },
  workflow_verify: { label: "Workflow verification", icon: ShieldCheck },
  agent_evaluate: { label: "Agent evaluation", icon: FlaskConical },
};

export const RUN_STATUS_META: Record<
  string,
  { label: string; icon: LucideIcon; className: string }
> = {
  running: { label: "Running", icon: Loader2, className: "text-blue" },
  completed: { label: "Completed", icon: CheckCircle2, className: "text-emerald" },
  failed: { label: "Failed", icon: XCircle, className: "text-red" },
  cancelled: { label: "Cancelled", icon: CircleSlash, className: "text-muted-foreground" },
  interrupted: { label: "Interrupted", icon: PauseCircle, className: "text-amber" },
};

export function runKindMeta(kind: string) {
  return RUN_KIND_META[kind] ?? { label: kind.replace(/_/g, " "), icon: Sparkles };
}

export function runStatusMeta(status: string) {
  return RUN_STATUS_META[status] ?? RUN_STATUS_META["running"]!;
}

function pick(obj: unknown, ...keys: string[]): string | null {
  if (!obj || typeof obj !== "object") return null;
  const o = obj as Record<string, unknown>;
  for (const k of keys) {
    const v = o[k];
    if (typeof v === "string" && v) return v;
    if (v && typeof v === "object") {
      const name = (v as Record<string, unknown>)["name"];
      if (typeof name === "string" && name) return name;
    }
  }
  return null;
}

/** The tool, agent or workflow the run produced. */
export function runOutputName(
  run: Pick<BackgroundRun, "result" | "request" | "kind">,
): string | null {
  return (
    pick(
      run.result,
      "tool_name",
      "workflow_name",
      "agent_name",
      "name",
      "tool",
      "workflow",
      "agent",
    ) ?? pick(run.request, "workflow_name", "tool_name")
  );
}

export function runOutputId(run: Pick<BackgroundRun, "result">): string | null {
  return pick(run.result, "tool_id", "agent_id", "id");
}

export function formatElapsed(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return "0s";
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

/** The page that shows a run. */
export function runPath(
  run: Pick<BackgroundRun, "id" | "kind" | "request" | "result" | "status">,
): string {
  const name = runOutputName(run);
  const req = (run.request ?? {}) as Record<string, unknown>;
  switch (run.kind) {
    case "workflow_plan":
      return `/workflows/new/ai?run=${encodeURIComponent(run.id)}`;
    case "agent": {
      const id = runOutputId(run);
      return run.status === "completed" && id
        ? `/agents/${encodeURIComponent(id)}`
        : `/?run=${encodeURIComponent(run.id)}`;
    }
    case "tool_synthesis": {
      const toolId = req["tool_id"];
      return toolId ? `/tools/${encodeURIComponent(String(toolId))}` : "/tools";
    }
    case "activity_synthesis": {
      const toolId = req["tool_id"];
      return toolId
        ? `/workflows/activities/${encodeURIComponent(String(toolId))}`
        : "/workflows/activities";
    }
    case "workflow_refine":
      return name
        ? `/workflows/${encodeURIComponent(name)}/refine?run=${encodeURIComponent(run.id)}`
        : "/workflows";
    case "workflow_verify":
      return name ? `/workflows/${encodeURIComponent(name)}` : "/workflows";
    case "agent_evaluate": {
      const agentId = req["agent_id"];
      return agentId ? `/agents/${encodeURIComponent(String(agentId))}` : "/agents";
    }
    default:
      return "/";
  }
}

/** Navigates to the page that shows a run, and asks it to open the run there. */
export function useOpenRun(): (run: BackgroundRun) => void {
  const router = useRouter();
  return useCallback(
    (run: BackgroundRun) => {
      useRunUiStore.getState().requestOpen(run.id, run.kind);
      router.history.push(runPath(run));
    },
    [router],
  );
}
