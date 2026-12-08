/**
 * `/reviews`: the human-review inbox — workflow steps waiting for a person to approve, edit or
 * reject them. Approve and edit continue the workflow with the corrections; reject stops it.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Clock, Inbox, UserCheck } from "lucide-react";

import { reviewsApi, type ReviewItem } from "@/api/knowledge";
import { QK } from "@/api/queryKeys";
import { ReviewDecisionForm } from "@/components/reviews/ReviewDecisionForm";
import { PageHeader } from "@/components/shared/PageHeader";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { PROVIDER } from "@/lib/provider";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/reviews")({
  head: () => ({ meta: [{ title: "Reviews — Agentic AI Design Patterns" }] }),
  component: ReviewsPage,
});

type Status = "pending" | "";

/** Who wakes when the review is decided. */
function engineLabel(engine: string | undefined): string {
  if (engine === "temporal") return PROVIDER.workflows;
  if (engine === "monitor") return "Monitor";
  return "Local engine";
}

function overdue(r: ReviewItem): boolean {
  if (!r.sla_seconds || r.status !== "pending") return false;
  return Date.now() - new Date(r.created_at).getTime() > r.sla_seconds * 1000;
}

function ReviewCard({ review }: { review: ReviewItem }) {
  const pending = review.status === "pending";
  return (
    <li className="space-y-3 rounded-xl border border-border bg-card/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <UserCheck className="h-4 w-4 text-primary" />
        <p className="font-medium">{review.title || `Review step ${review.step_id}`}</p>
        {review.workflow_name && (
          <Link
            to="/workflows/$workflowName"
            params={{ workflowName: review.workflow_name }}
            className="text-xs text-primary hover:underline"
          >
            {review.workflow_name}
          </Link>
        )}
        <Badge variant="outline">{engineLabel(review.engine)}</Badge>
        {!pending && <Badge variant="outline">{review.status}</Badge>}
        {overdue(review) && (
          <Badge variant="outline" className="border-red-500/30 text-red-300">
            <Clock className="h-3 w-3" /> overdue
          </Badge>
        )}
        <span className="ml-auto text-xs text-muted-foreground">
          {formatRelative(review.created_at)}
          {review.reviewer_role ? ` · for ${review.reviewer_role}` : ""}
        </span>
      </div>
      {review.instructions && (
        <p className="text-sm text-muted-foreground">{review.instructions}</p>
      )}
      {pending ? (
        <ReviewDecisionForm review={review} />
      ) : (
        <p className="text-xs text-muted-foreground">
          {review.decided_by ? `${review.decided_by} · ` : ""}
          {review.decided_at ? formatRelative(review.decided_at) : ""}
          {review.comment ? ` — ${review.comment}` : ""}
        </p>
      )}
    </li>
  );
}

function ReviewsPage() {
  const [status, setStatus] = useState<Status>("pending");
  const q = useQuery({
    queryKey: QK.reviews(status),
    queryFn: () => reviewsApi.list(status),
    refetchInterval: 10_000,
  });
  const list = q.data ?? [];
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Govern"
        title="Reviews"
        description={`Workflow steps waiting for a person. Approving or editing continues the run with your corrections — on the local engine or in ${PROVIDER.workflows} — and rejecting stops it.`}
      />
      <div className="flex rounded-lg border border-border p-0.5 text-xs" role="tablist">
        {(
          [
            ["pending", "Waiting"],
            ["", "All"],
          ] as Array<[Status, string]>
        ).map(([v, label]) => (
          <button
            key={label}
            type="button"
            onClick={() => setStatus(v)}
            className={cn(
              "rounded-md px-3 py-1",
              status === v
                ? "bg-muted text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {label}
          </button>
        ))}
      </div>
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Inbox />}
          title={status === "pending" ? "Nothing is waiting for review" : "No reviews yet"}
          description="Steps of type human review appear here when a run reaches them."
        />
      ) : (
        <ul className="space-y-3">
          {list.map((r) => (
            <ReviewCard key={r.id} review={r} />
          ))}
        </ul>
      )}
    </div>
  );
}
