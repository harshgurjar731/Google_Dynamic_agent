/**
 * Shows, on any page, the questions a background run stopped to ask, unless the page that owns
 * the run shows them itself. A build never sits waiting for an answer nobody can see.
 */
import { useMemo } from "react";

import { PlanDecisionPanel } from "@/components/workflows/PlanDecisionPanel";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { isHosted, pendingQuestion, useHostedVersion } from "@/lib/runs/questionHosts";
import { useRunLogVersion, useRunsStore } from "@/stores/runs";

import { runKindMeta } from "./runMeta";

export function RunQuestions() {
  const runs = useRunsStore((s) => s.runs);
  const versions = useRunLogVersion((s) => s.versions);
  const hostedVersion = useHostedVersion();

  const waiting = useMemo(() => {
    void versions;
    void hostedVersion;
    return Object.values(runs)
      .filter((r) => r.status === "running" && !isHosted(r.id))
      .map((r) => ({ run: r, question: pendingQuestion(r.id) }))
      .filter((x) => x.question !== null);
  }, [runs, versions, hostedVersion]);

  const first = waiting[0];
  if (!first?.question) return null;
  const meta = runKindMeta(first.run.kind);
  return (
    <Dialog open>
      <DialogContent
        className="max-h-[90vh] max-w-3xl overflow-y-auto"
        onInteractOutside={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{first.run.title}</DialogTitle>
          <DialogDescription>
            {meta.label} is waiting for your answer
            {waiting.length > 1 ? ` (${waiting.length} runs are waiting)` : ""}.
          </DialogDescription>
        </DialogHeader>
        <PlanDecisionPanel runId={first.run.id} question={first.question} />
      </DialogContent>
    </Dialog>
  );
}
