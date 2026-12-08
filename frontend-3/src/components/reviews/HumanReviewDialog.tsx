/** The review window, shown when a run is waiting for a person at one of its steps. */
import type { ReviewItem } from "@/api/knowledge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

import { ReviewDecisionForm } from "./ReviewDecisionForm";

export function HumanReviewDialog({
  review,
  open,
  onOpenChange,
  onDecided,
}: {
  review: ReviewItem | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onDecided?: ((r: ReviewItem) => void) | undefined;
}) {
  return (
    <Dialog open={open && !!review} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{review?.title || `Review: ${review?.step_id ?? ""}`}</DialogTitle>
          <DialogDescription>The run is paused here until someone decides.</DialogDescription>
        </DialogHeader>
        {review && (
          <ReviewDecisionForm
            review={review}
            onDecided={(r) => {
              onDecided?.(r);
              onOpenChange(false);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
