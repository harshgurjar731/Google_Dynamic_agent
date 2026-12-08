/**
 * Refine a saved workflow by conversation: say what to change, review the proposal on the graph,
 * apply it, undo it, and publish when it is right. In the planner (`origin="planner"`) the turns
 * are marked and publishing is left to the planner's Accept step.
 */
import { Link } from "@tanstack/react-router";
import { Loader2, Pencil, Rocket, Undo2 } from "lucide-react";

import { errorMessage } from "@/api/client";
import { ResizeHandle, useResizablePanel } from "@/components/shared/ResizeHandle";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import { ValidationSummary } from "../ValidationPanel";
import { RefineCanvas } from "./RefineCanvas";
import { RefineConversation } from "./RefineConversation";
import { useWorkflowRefine } from "./useWorkflowRefine";
import { VersionHistorySheet } from "./VersionHistorySheet";

export function RefineWorkspace({
  name,
  executionId,
  origin = "editor",
  className,
}: {
  name: string;
  executionId?: string | null | undefined;
  origin?: "editor" | "planner";
  className?: string | undefined;
}) {
  const refine = useWorkflowRefine({ name, executionId, origin });
  const panel = useResizablePanel({
    storageKey: "refine-conversation",
    defaultWidth: 420,
    min: 320,
    max: 680,
    edge: "right",
  });

  if (refine.loading)
    return (
      <p className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading the workflow…
      </p>
    );
  if (!refine.workflow)
    return <p className="p-6 text-sm text-red-400">{errorMessage(refine.workflowError)}</p>;

  return (
    <div className={cn("flex h-full min-h-[520px] flex-col", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate font-mono text-sm font-semibold">{name}</span>
          <ValidationSummary result={refine.validation} />
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            variant="outline"
            size="sm"
            disabled={!refine.canUndo || !!refine.busy}
            onClick={() => void refine.undo()}
          >
            {refine.busy === "undo" ? <Loader2 className="animate-spin" /> : <Undo2 />} Undo
          </Button>
          <VersionHistorySheet
            versions={refine.versions}
            onRestore={(n) => void refine.restore(n)}
            busy={!!refine.busy}
          />
          {origin === "editor" && (
            <>
              <Button variant="outline" size="sm" asChild>
                <Link to="/workflows/$workflowName/edit" params={{ workflowName: name }}>
                  <Pencil /> Builder
                </Link>
              </Button>
              <Button size="sm" disabled={!!refine.busy} onClick={() => void refine.publish()}>
                {refine.busy === "publish" ? <Loader2 className="animate-spin" /> : <Rocket />}{" "}
                Publish
              </Button>
            </>
          )}
        </div>
      </div>
      <div className="flex min-h-0 flex-1">
        <div className="relative shrink-0 border-r border-border" style={{ width: panel.width }}>
          <RefineConversation refine={refine} />
          <ResizeHandle panel={panel} label="Resize the conversation" />
        </div>
        <div className="min-w-0 flex-1 p-2">
          <RefineCanvas refine={refine} />
        </div>
      </div>
    </div>
  );
}
