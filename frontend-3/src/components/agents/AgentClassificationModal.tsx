/** A dialog to edit an agent's domain classification. */
import { DomainClassificationEditor } from "@/components/ontology/DomainClassificationEditor";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

export function AgentClassificationModal({
  agentId,
  agentName,
  open,
  onOpenChange,
}: {
  agentId: string;
  agentName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Classify {agentName}</DialogTitle>
          <DialogDescription>
            The domains and tier the planner uses to find this agent.
          </DialogDescription>
        </DialogHeader>
        <DomainClassificationEditor subjectType="agent" subjectId={agentId} />
      </DialogContent>
    </Dialog>
  );
}
