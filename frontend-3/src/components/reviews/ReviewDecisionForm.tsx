/**
 * Deciding a human review: what to check, the values that may be corrected, and the decision
 * (approve, edit or reject). Shared by the review inbox and the run page. Only fields that were
 * actually changed are sent as corrections; any correction turns an approval into an edit.
 */
import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Check, Clock, Loader2, PencilLine, X } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { reviewsApi, type ReviewDecision, type ReviewItem } from "@/api/knowledge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ExecutionResult } from "@/components/workflows/result/ExecutionResult";
import { humaniseKey } from "@/components/workflows/result/resultModel";
import { useAllowed } from "@/lib/policy";

type Kind = "boolean" | "number" | "text" | "long" | "json";

/** Time left before the review times out, or null when there is no SLA. */
export function slaLeft(
  review: Pick<ReviewItem, "created_at" | "sla_seconds">,
  now = Date.now(),
): { ms: number; label: string; overdue: boolean } | null {
  if (!review.sla_seconds) return null;
  const created = Date.parse(
    review.created_at.endsWith("Z") || /[+-]\d\d:\d\d$/.test(review.created_at)
      ? review.created_at
      : `${review.created_at}Z`,
  );
  if (Number.isNaN(created)) return null;
  const ms = created + review.sla_seconds * 1000 - now;
  const abs = Math.abs(ms);
  const m = Math.round(abs / 60000);
  const label =
    m < 60
      ? `${m} min`
      : m < 1440
        ? `${Math.floor(m / 60)} h ${m % 60} min`
        : `${Math.floor(m / 1440)} d`;
  return { ms, label: ms >= 0 ? `${label} left` : `${label} overdue`, overdue: ms < 0 };
}

/** The value the step produced for a correctable key, searched breadth-first through the payload. */
export function producedValue(payload: unknown, key: string): unknown {
  const queue: unknown[] = [payload];
  for (let depth = 0; queue.length && depth < 4; depth++) {
    const next: unknown[] = [];
    for (const v of queue) {
      if (v && typeof v === "object" && !Array.isArray(v)) {
        const o = v as Record<string, unknown>;
        if (key in o) return o[key];
        next.push(...Object.values(o));
      }
    }
    queue.splice(0, queue.length, ...next);
  }
  return undefined;
}

export function kindOf(v: unknown): Kind {
  if (typeof v === "boolean") return "boolean";
  if (typeof v === "number") return "number";
  if (v && typeof v === "object") return "json";
  if (typeof v === "string" && (v.length > 80 || v.includes("\n"))) return "long";
  return "text";
}

export function toDraft(v: unknown, kind: Kind): string {
  if (v === undefined || v === null) return "";
  if (kind === "json") return JSON.stringify(v, null, 2);
  return String(v);
}

/** The draft as a typed value; throws with a readable message when it does not parse. */
export function fromDraft(draft: string, kind: Kind, label: string): unknown {
  if (kind === "boolean") return draft === "true";
  if (kind === "number") {
    const n = Number(draft);
    if (draft.trim() === "" || Number.isNaN(n)) throw new Error(`${label} must be a number.`);
    return n;
  }
  if (kind === "json") {
    try {
      return JSON.parse(draft);
    } catch {
      throw new Error(`${label} is not valid JSON.`);
    }
  }
  return draft;
}

export function ReviewDecisionForm({
  review,
  onDecided,
}: {
  review: ReviewItem;
  onDecided?: ((r: ReviewItem) => void) | undefined;
}) {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canDecide = allowed("POST", `/api/reviews/${review.id}/decision`);
  const fields = useMemo(
    () =>
      (review.editable ?? []).map((key) => {
        const value = producedValue(review.payload, key);
        const kind = kindOf(value);
        return { key, label: humaniseKey(key), value, kind, initial: toDraft(value, kind) };
      }),
    [review],
  );
  const [drafts, setDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.key, f.initial])),
  );
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState<ReviewDecision | null>(null);
  const sla = slaLeft(review);
  const pending = review.status === "pending";
  const changed = fields.filter((f) => (drafts[f.key] ?? "") !== f.initial);

  const decide = async (decision: ReviewDecision) => {
    let edits: Record<string, unknown> = {};
    try {
      edits = Object.fromEntries(
        changed.map((f) => [f.key, fromDraft(drafts[f.key] ?? "", f.kind, f.label)]),
      );
    } catch (e) {
      toast.error((e as Error).message);
      return;
    }
    const final: ReviewDecision = decision === "approve" && changed.length ? "edit" : decision;
    if (final === "reject" && !comment.trim() && !window.confirm("Reject without a comment?"))
      return;
    setBusy(decision);
    try {
      const r = await reviewsApi.decide(review.id, {
        decision: final,
        ...(comment.trim() ? { comment: comment.trim() } : {}),
        ...(final === "edit" ? { edits } : {}),
      });
      toast.success(
        final === "reject"
          ? "Rejected — the run stops at this step."
          : final === "edit"
            ? "Approved with corrections."
            : "Approved.",
      );
      void qc.invalidateQueries({ queryKey: ["reviews"] });
      onDecided?.(r);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {review.workflow_name && <span className="font-mono">{review.workflow_name}</span>}
        <span>step {review.step_id}</span>
        {review.reviewer_role && <span>· for {review.reviewer_role}</span>}
        {pending && sla && (
          <span
            className={`ml-auto inline-flex items-center gap-1 ${sla.overdue ? "text-red-400" : sla.ms < 15 * 60_000 ? "text-amber-300" : ""}`}
          >
            <Clock className="h-3.5 w-3.5" /> {sla.label}
          </span>
        )}
        {!pending && (
          <span className="ml-auto rounded bg-muted px-2 py-0.5 capitalize">
            {review.status}
            {review.decided_by ? ` by ${review.decided_by}` : ""}
          </span>
        )}
      </div>
      <section className="space-y-2">
        <h3 className="text-sm font-semibold">What to check</h3>
        {review.instructions && (
          <p className="rounded-md border-l-2 border-primary/50 bg-muted/30 px-3 py-2 text-sm">
            {review.instructions}
          </p>
        )}
        <div className="max-h-[45vh] overflow-auto rounded-md border border-border p-3">
          <ExecutionResult result={review.payload} executionId={review.execution_id} />
        </div>
      </section>
      {fields.length > 0 && pending && (
        <section className="space-y-3">
          <h3 className="text-sm font-semibold">Correct if wrong</h3>
          {fields.map((f) => (
            <div key={f.key} className="space-y-1">
              <Label className="flex items-center gap-2">
                {f.label}
                {(drafts[f.key] ?? "") !== f.initial && (
                  <span className="text-[10px] text-amber-300">changed</span>
                )}
              </Label>
              {f.kind === "boolean" ? (
                <Switch
                  checked={drafts[f.key] === "true"}
                  onCheckedChange={(c) => setDrafts((d) => ({ ...d, [f.key]: String(c) }))}
                  disabled={!canDecide}
                />
              ) : f.kind === "long" || f.kind === "json" ? (
                <Textarea
                  rows={f.kind === "json" ? 6 : 4}
                  className={f.kind === "json" ? "font-mono text-xs" : ""}
                  value={drafts[f.key] ?? ""}
                  onChange={(e) => setDrafts((d) => ({ ...d, [f.key]: e.target.value }))}
                  disabled={!canDecide}
                />
              ) : (
                <Input
                  type={f.kind === "number" ? "number" : "text"}
                  value={drafts[f.key] ?? ""}
                  onChange={(e) => setDrafts((d) => ({ ...d, [f.key]: e.target.value }))}
                  disabled={!canDecide}
                />
              )}
            </div>
          ))}
        </section>
      )}
      {!pending && review.edits && Object.keys(review.edits).length > 0 && (
        <section className="space-y-1 text-sm">
          <h3 className="font-semibold">Corrections</h3>
          {Object.entries(review.edits).map(([k, v]) => (
            <p key={k}>
              <span className="text-muted-foreground">{humaniseKey(k)}:</span>{" "}
              {typeof v === "object" ? JSON.stringify(v) : String(v)}
            </p>
          ))}
        </section>
      )}
      {pending ? (
        canDecide ? (
          <section className="space-y-2">
            <Textarea
              rows={2}
              placeholder="Comment (optional; recorded with the decision)"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
            <div className="flex flex-wrap justify-end gap-2">
              <Button
                variant="outline"
                className="text-red-400"
                disabled={!!busy}
                onClick={() => void decide("reject")}
              >
                {busy === "reject" ? <Loader2 className="animate-spin" /> : <X />} Reject
              </Button>
              <Button disabled={!!busy} onClick={() => void decide("approve")}>
                {busy === "approve" ? (
                  <Loader2 className="animate-spin" />
                ) : changed.length ? (
                  <PencilLine />
                ) : (
                  <Check />
                )}
                {changed.length
                  ? `Approve with ${changed.length} correction${changed.length === 1 ? "" : "s"}`
                  : "Approve"}
              </Button>
            </div>
          </section>
        ) : (
          <p className="text-sm text-muted-foreground">
            You can see this review, but your role cannot decide it.
          </p>
        )
      ) : (
        review.comment && <p className="text-sm text-muted-foreground">“{review.comment}”</p>
      )}
    </div>
  );
}
