/**
 * "Fix this activity" on a failed workflow step: finds the activity the step ran (the pinned
 * version, else the active one), hands the step's error and input to its page, and opens it,
 * where "Rebuild from an error" starts prefilled. `FixWithAiButton` opens Refine with
 * `?execution=`.
 */
import { useState } from "react";
import { useRouter } from "@tanstack/react-router";
import { Loader2, Wand2, Wrench } from "lucide-react";
import { toast } from "sonner";

import { toolsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useAllowed } from "@/lib/policy";
import { handOffRebuild } from "@/lib/rebuildHandoff";
import type { WorkflowDefinition, WorkflowStep } from "@/types";

export function toolStepFor(
  def: WorkflowDefinition | null | undefined,
  stepId: string,
): WorkflowStep | null {
  const s = def?.steps.find((x) => x.id === stepId);
  return s && s.type === "tool" && typeof s.config?.["tool_name"] === "string" ? s : null;
}

export function parseInput(input: unknown): Record<string, unknown> | null {
  if (input && typeof input === "object" && !Array.isArray(input))
    return input as Record<string, unknown>;
  if (typeof input === "string") {
    try {
      const v = JSON.parse(input) as unknown;
      return v && typeof v === "object" && !Array.isArray(v)
        ? (v as Record<string, unknown>)
        : null;
    } catch {
      return null;
    }
  }
  if (Array.isArray(input) && input.length === 1) return parseInput(input[0]);
  return null;
}

export function FixStepButton({
  definition,
  stepId,
  error,
  input,
  workflowName,
  executionId,
  size = "xs",
}: {
  definition: WorkflowDefinition | null | undefined;
  stepId: string;
  error?: string | null | undefined;
  input?: unknown;
  workflowName: string;
  executionId?: string | null | undefined;
  size?: "xs" | "sm";
}) {
  const router = useRouter();
  const allowed = useAllowed();
  const [busy, setBusy] = useState(false);
  const step = toolStepFor(definition, stepId);
  if (!step || !allowed("POST", "/api/runs/rebuild")) return null;
  const toolName = String(step.config["tool_name"]);
  const pinned = step.config["tool_version"] as string | undefined;

  const open = async () => {
    setBusy(true);
    try {
      const list = await toolsApi.versions(toolName);
      const pick =
        (pinned ? list.find((v) => v.version === pinned || v.hash === pinned) : undefined) ??
        list.find((v) => v.is_active || v.status === "active") ??
        list[0];
      if (!pick) {
        toast.error(
          `'${toolName}' no longer exists — rebuild it from the workflow's prerequisites.`,
        );
        return;
      }
      handOffRebuild(toolName, {
        error: error ?? "",
        input: parseInput(input) ?? undefined,
        comment: `Failed in workflow ${workflowName} at step ${stepId}${executionId ? ` (run ${executionId})` : ""}.`,
      });
      const id = pick.id;
      const base = pick.purpose === "activity" ? "/workflows/activities" : "/tools";
      router.history.push(`${base}/${encodeURIComponent(id)}`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button size={size} variant="outline" onClick={() => void open()} disabled={busy}>
      {busy ? <Loader2 className="animate-spin" /> : <Wrench />} Fix this activity
    </Button>
  );
}

export function FixWithAiButton({
  workflowName,
  executionId,
  size = "xs",
}: {
  workflowName: string;
  executionId?: string | null | undefined;
  size?: "xs" | "sm";
}) {
  const router = useRouter();
  const allowed = useAllowed();
  if (!allowed("POST", "/api/runs/workflow-refine")) return null;
  const q = executionId ? `?execution=${encodeURIComponent(executionId)}` : "";
  return (
    <Button
      size={size}
      variant="outline"
      onClick={() =>
        router.history.push(`/workflows/${encodeURIComponent(workflowName)}/refine${q}`)
      }
    >
      <Wand2 /> Fix with AI
    </Button>
  );
}

export function fixStepActions(opts: {
  definition: WorkflowDefinition | null | undefined;
  workflowName: string;
  executionId?: string | null | undefined;
  stepId: string;
  error?: string | null | undefined;
  input?: unknown;
}) {
  return (
    <div className="flex flex-wrap gap-1.5">
      <FixStepButton {...opts} />
      <FixWithAiButton workflowName={opts.workflowName} executionId={opts.executionId} />
    </div>
  );
}
