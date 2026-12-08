/**
 * The refine conversation: each instruction and what came of it, with the composer underneath.
 * The composer offers one-click prompts drawn from what is wrong with the workflow now. Opened
 * from a failed run, the first request is to fix it.
 */
import { useEffect, useRef, useState } from "react";
import { Lightbulb, Loader2, MessageSquareText, Send, Wrench } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { RevisionSuggestion } from "@/types";

import {
  AssistantTurn,
  FocusChips,
  PendingTurn,
  UserTurn,
  type ProposalHandlers,
} from "./RevisionMessages";
import type { WorkflowRefine } from "./useWorkflowRefine";

function SuggestionChips({
  suggestions,
  onPick,
}: {
  suggestions: RevisionSuggestion[];
  onPick: (s: RevisionSuggestion) => void;
}) {
  if (!suggestions.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {suggestions.slice(0, 6).map((s, i) => (
        <button
          key={`${s.title}-${i}`}
          type="button"
          onClick={() => onPick(s)}
          title={s.prompt}
          className={cn(
            "inline-flex max-w-full items-center gap-1 truncate rounded-full border px-2.5 py-1 text-[11px] transition-colors",
            s.kind === "fix"
              ? "border-red-500/30 text-red-200 hover:bg-red-500/10"
              : "border-border text-muted-foreground hover:bg-accent/40",
          )}
        >
          {s.kind === "fix" ? (
            <Wrench className="h-3 w-3 shrink-0" />
          ) : (
            <Lightbulb className="h-3 w-3 shrink-0" />
          )}
          <span className="truncate">{s.title}</span>
        </button>
      ))}
    </div>
  );
}

function EmptyConversation({ fromRun }: { fromRun: boolean }) {
  return (
    <div className="flex flex-col items-center gap-2 py-10 text-center">
      <MessageSquareText className="h-8 w-8 text-muted-foreground" />
      <p className="text-sm font-medium">Tell me what to change</p>
      <p className="max-w-xs text-xs text-muted-foreground">
        {fromRun
          ? "Send as it is to fix the run that failed, or say what you expected instead."
          : "Describe the change in your own words. Pick steps on the canvas to focus on them. Nothing changes until you apply it."}
      </p>
    </div>
  );
}

export function RefineConversation({
  refine,
  className,
}: {
  refine: WorkflowRefine;
  className?: string;
}) {
  const fromRun = !!refine.executionId;
  const [text, setText] = useState(fromRun ? "Fix the failure in the last run." : "");
  const box = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [refine.revisions.length, refine.run?.id]);

  // Auto-grow the composer.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [text]);

  const handlers: ProposalHandlers = {
    previewId: refine.previewId,
    onPreview: refine.setPreviewId,
    onApply: (rev, allowErrors) => void refine.apply(rev, allowErrors),
    onDiscard: (rev) => void refine.discard(rev),
    busy: refine.busy,
  };

  const send = () => {
    if (refine.run || refine.busy) return;
    void refine.instruct(text);
    setText("");
  };

  return (
    <div className={cn("flex h-full min-h-0 flex-col", className)}>
      <div className="custom-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        {!refine.revisions.length && !refine.run && <EmptyConversation fromRun={fromRun} />}
        {refine.revisions.map((rev) => (
          <div key={rev.id} className="space-y-2">
            <UserTurn
              text={rev.instruction}
              focus={rev.focus_step_ids}
              planner={rev.origin === "planner"}
            />
            <AssistantTurn rev={rev} handlers={handlers} />
          </div>
        ))}
        {refine.run && (
          <div className="space-y-2">
            <UserTurn
              text={String(refine.run.request?.["instruction"] ?? "")}
              focus={[]}
              planner={refine.origin === "planner"}
            />
            <PendingTurn runId={refine.run.id} />
          </div>
        )}
        <div ref={end} />
      </div>
      <div className="space-y-2 border-t border-border p-3">
        <SuggestionChips suggestions={refine.suggestions} onPick={(s) => setText(s.prompt)} />
        <FocusChips ids={refine.focus} onRemove={refine.toggleFocus} />
        <div className="flex items-end gap-2">
          <Textarea
            ref={box}
            rows={2}
            value={text}
            placeholder="e.g. Add a human review before the email is sent"
            className="min-h-[44px] resize-none"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <Button
            size="icon"
            onClick={send}
            disabled={!!refine.run || !!refine.busy || (!text.trim() && !fromRun)}
            aria-label="Send"
          >
            {refine.run || refine.busy === "propose" ? (
              <Loader2 className="animate-spin" />
            ) : (
              <Send />
            )}
          </Button>
        </div>
      </div>
    </div>
  );
}
