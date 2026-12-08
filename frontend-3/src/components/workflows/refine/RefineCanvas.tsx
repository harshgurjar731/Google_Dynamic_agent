/**
 * The refine canvas: the workflow as it is, or a proposal previewed over it. Clicking a step opens
 * an action bar: focus the conversation on it, see its details, or make a direct edit (remove it,
 * start the workflow there). A direct edit is still a proposal, with the same diff and review.
 */
import { useMemo, useState } from "react";
import { Eye, Flag, Info, Target, Trash2, X } from "lucide-react";

import { GraphCanvas } from "@/components/graph/GraphCanvas";
import { summarizeStep } from "@/components/graph/stepSummary";
import { Button } from "@/components/ui/button";

import { StepDetailsDialog } from "../StepDetailsDialog";
import { revisionGraph } from "./revisionGraph";
import type { WorkflowRefine } from "./useWorkflowRefine";

export function RefineCanvas({ refine }: { refine: WorkflowRefine }) {
  const current = refine.workflow;
  const proposal = refine.preview?.proposed_definition ?? null;
  const [picked, setPicked] = useState<string | null>(null);
  const [details, setDetails] = useState<string | null>(null);

  const graph = useMemo(() => {
    if (!current) return { nodes: [], edges: [] };
    const g = revisionGraph(current, proposal, refine.issues);
    return {
      nodes: g.nodes.map((n) => ({
        ...n,
        data: {
          ...n.data,
          selected: n.id === picked || refine.focus.includes(n.id),
          summary: summarizeStep(n.data.step, refine.catalog),
        },
      })),
      edges: g.edges,
    };
  }, [current, proposal, refine.issues, refine.focus, refine.catalog, picked]);

  if (!current) return null;
  const shown = proposal ?? current;
  const step =
    shown.steps.find((s) => s.id === picked) ?? current.steps.find((s) => s.id === picked) ?? null;
  const detailStep = shown.steps.find((s) => s.id === details) ?? null;
  const isEntry = (shown.entry_step ?? shown.steps[0]?.id) === picked;

  return (
    <div className="relative h-full">
      <GraphCanvas
        nodes={graph.nodes}
        edges={graph.edges}
        catalog={refine.catalog}
        onNodeClick={(n) => setPicked(n.id)}
        onPaneClick={() => setPicked(null)}
        fitKey={`${refine.previewId ?? "current"}:${shown.steps.length}`}
        overlay={
          proposal ? (
            <div className="absolute top-2 left-2 z-10 flex items-center gap-2 rounded-md border border-primary/40 bg-background/90 px-2.5 py-1 text-xs">
              <Eye className="h-3.5 w-3.5 text-primary" /> Previewing the proposal
              <button type="button" className="underline" onClick={() => refine.setPreviewId(null)}>
                show current
              </button>
            </div>
          ) : null
        }
      />
      {step && (
        <div className="absolute bottom-3 left-1/2 z-10 flex -translate-x-1/2 items-center gap-1 rounded-lg border border-border bg-background/95 p-1 shadow-lg">
          <span className="px-2 font-mono text-xs">{step.id}</span>
          <Button size="sm" variant="ghost" onClick={() => refine.toggleFocus(step.id)}>
            <Target /> {refine.focus.includes(step.id) ? "Unfocus" : "Focus"}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setDetails(step.id)}>
            <Info /> Details
          </Button>
          {!proposal && (
            <>
              <Button
                size="sm"
                variant="ghost"
                disabled={current.steps.length <= 1 || !!refine.busy}
                onClick={() => {
                  void refine.edit(`Remove step ${step.id}`, [
                    { op: "remove_step", step_id: step.id },
                  ]);
                  setPicked(null);
                }}
              >
                <Trash2 /> Remove
              </Button>
              {!isEntry && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={!!refine.busy}
                  onClick={() =>
                    void refine.edit(`Start the workflow at ${step.id}`, [
                      { op: "set_entry_step", step_id: step.id },
                    ])
                  }
                >
                  <Flag /> Start here
                </Button>
              )}
            </>
          )}
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            onClick={() => setPicked(null)}
            aria-label="Close"
          >
            <X />
          </Button>
        </div>
      )}
      <StepDetailsDialog
        step={detailStep}
        definition={shown}
        issues={refine.issues}
        onOpenChange={(o) => !o && setDetails(null)}
      />
    </div>
  );
}
