/** A dialog to edit a workflow's domain classification. */
import { DomainClassificationEditor } from "@/components/ontology/DomainClassificationEditor";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

export function WorkflowClassificationModal({
  workflowName,
  open,
  onOpenChange,
}: {
  workflowName: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open && !!workflowName} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Classify “{workflowName}”</DialogTitle>
          <DialogDescription>
            Domains help the planner reuse this workflow and find related ones.
          </DialogDescription>
        </DialogHeader>
        {workflowName && (
          <DomainClassificationEditor subjectType="workflow" subjectId={workflowName} />
        )}
      </DialogContent>
    </Dialog>
  );
}
