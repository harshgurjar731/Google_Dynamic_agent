/**
 * The question a run stopped to ask. Planning pauses when an activity or agent cannot be built
 * after every automatic attempt, or when the built workflow is ready to test and keep; synthesis
 * runs pause for build prerequisites. Each new question opens itself; a stray click outside does
 * not dismiss it; nothing is rolled back or accepted until the user answers or the countdown
 * takes the default.
 */
import { useEffect, useState, type ReactNode } from "react";
import { BellRing, Check, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { runsApi, type BackgroundRun } from "@/api/runs";
import { DecisionCountdown } from "@/components/runs/DecisionCountdown";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { PrerequisitesForm } from "@/components/vault/PrerequisitesForm";
import type { PendingQuestion } from "@/lib/runs/questionHosts";
import { cn } from "@/lib/utils";

const OPTION_TEXT: Record<string, { label: string; detail: string }> = {
  retry: {
    label: "Retry",
    detail: "Build it again — add guidance below if you know what went wrong.",
  },
  agent: {
    label: "Use an agent instead",
    detail: "Replace the activity with an agent step that does the work.",
  },
  rollback: { label: "Roll back", detail: "Undo everything this plan created and stop." },
  manual: {
    label: "I'll fix it myself",
    detail: "Keep what was built and leave the failed parts for you.",
  },
  test: { label: "Test it", detail: "Run the scenarios against the workflow before keeping it." },
  accept: { label: "Accept", detail: "Keep the workflow and publish it." },
  draft: { label: "Keep as draft", detail: "Save it unpublished, to finish later." },
  apply_fix: { label: "Apply the fix", detail: "Apply the planned changes and re-test." },
  skip_fix: { label: "Skip", detail: "Keep the workflow as it is." },
  apply_revision: { label: "Apply", detail: "Use the revised instructions." },
  keep_instructions: { label: "Keep current", detail: "Leave the instructions as they are." },
  continue: { label: "Continue", detail: "Build with these answers." },
  cancel: { label: "Stop the build", detail: "Nothing more is built." },
};

function optionText(o: string) {
  return OPTION_TEXT[o] ?? { label: o.replace(/_/g, " "), detail: "" };
}

function str(v: unknown): string {
  return typeof v === "string" ? v : v == null ? "" : String(v);
}

function Details({ q }: { q: PendingQuestion }) {
  const d = q.data;
  const failures = (Array.isArray(d["failures"]) ? d["failures"] : []) as Array<
    Record<string, unknown>
  >;
  const created = (Array.isArray(d["created"]) ? d["created"] : []) as Array<
    Record<string, unknown>
  >;
  const scenarioFailures = (
    Array.isArray(d["scenario_failures"]) ? d["scenario_failures"] : []
  ) as Array<Record<string, unknown>>;
  const fixItems = (Array.isArray(d["fix_items"]) ? d["fix_items"] : []) as unknown[];
  const blocks: ReactNode[] = [];
  if (failures.length)
    blocks.push(
      <ul key="f" className="space-y-1">
        {failures.map((f, i) => (
          <li
            key={i}
            className="rounded-md border border-red-500/30 bg-red-500/5 px-2 py-1.5 text-xs"
          >
            <b>{str(f["name"] ?? f["step_id"] ?? f["id"])}</b>
            {f["error"] ? <span className="text-red-300"> — {str(f["error"])}</span> : null}
          </li>
        ))}
      </ul>,
    );
  if (d["workflow_name"])
    blocks.push(
      <p key="w" className="text-xs text-muted-foreground">
        <span className="font-mono text-foreground">{str(d["workflow_name"])}</span>
        {d["step_count"] ? ` · ${str(d["step_count"])} steps` : ""}
        {d["verified"] === false && d["not_verified_reason"]
          ? ` · not verified: ${str(d["not_verified_reason"])}`
          : d["verified"]
            ? " · verified"
            : ""}
      </p>,
    );
  if (d["fix_summary"])
    blocks.push(
      <p key="fs" className="text-sm">
        {str(d["fix_summary"])}
      </p>,
    );
  if (fixItems.length)
    blocks.push(
      <ul key="fi" className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
        {fixItems.map((x, i) => (
          <li key={i}>
            {typeof x === "string"
              ? x
              : str((x as Record<string, unknown>)["summary"] ?? JSON.stringify(x))}
          </li>
        ))}
      </ul>,
    );
  if (scenarioFailures.length)
    blocks.push(
      <p key="sf" className="text-xs text-amber-300">
        Failed: {scenarioFailures.map((s) => str(s["name"] ?? s["scenario"] ?? s["id"])).join(", ")}
      </p>,
    );
  if (d["revised"])
    blocks.push(
      <div key="rv" className="grid gap-2 sm:grid-cols-2">
        <div>
          <p className="eyebrow mb-1">Current</p>
          <pre className="custom-scrollbar max-h-48 overflow-auto rounded-md bg-muted/40 p-2 text-[11px] whitespace-pre-wrap">
            {str(d["current"])}
          </pre>
        </div>
        <div>
          <p className="eyebrow mb-1">Revised</p>
          <pre className="custom-scrollbar max-h-48 overflow-auto rounded-md bg-primary/5 p-2 text-[11px] whitespace-pre-wrap">
            {str(d["revised"])}
          </pre>
        </div>
      </div>,
    );
  if (created.length)
    blocks.push(
      <p key="c" className="text-[11px] text-muted-foreground">
        Created so far: {created.map((c) => str(c["name"] ?? c["ref"])).join(", ")}
      </p>,
    );
  return blocks.length ? <div className="space-y-2">{blocks}</div> : null;
}

/** The answer form for one question. Used in the global dialog and inline. */
export function PlanDecisionPanel({
  runId,
  question,
  onAnswered,
}: {
  runId: string;
  question: PendingQuestion;
  onAnswered?: (() => void) | undefined;
}) {
  const recommended = question.default ?? str(question.data["recommended"]);
  const [choice, setChoice] = useState<string>(recommended || question.options[0] || "");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const messageOptions = (question.data["message_options"] as string[] | undefined) ?? [];
  useEffect(() => {
    setChoice(recommended || question.options[0] || "");
    setMessage("");
  }, [question.id, recommended, question.options]);

  if (question.kind === "prerequisites") {
    return (
      <div className="space-y-3">
        <PrerequisitesForm runId={runId} question={question} onDone={onAnswered} />
        <DecisionCountdown runId={runId} decisionId={question.id} recommended={recommended} />
      </div>
    );
  }

  const submit = async () => {
    setBusy(true);
    try {
      const extra =
        messageOptions.includes(choice) && message.trim() ? { message: message.trim() } : {};
      await runsApi.decide(runId, question.id, choice, extra);
      onAnswered?.();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <Details q={question} />
      <div className="space-y-1.5" role="radiogroup">
        {question.options.map((o) => {
          const t = optionText(o);
          const on = choice === o;
          return (
            <button
              key={o}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => setChoice(o)}
              className={cn(
                "flex w-full items-start gap-2.5 rounded-lg border px-3 py-2 text-left transition-colors",
                on ? "border-primary/60 bg-primary/10" : "border-border hover:bg-accent/40",
              )}
            >
              <span
                className={cn(
                  "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border",
                  on ? "border-primary bg-primary text-primary-foreground" : "border-border-strong",
                )}
              >
                {on && <Check className="h-2.5 w-2.5" />}
              </span>
              <span className="min-w-0">
                <span className="text-sm font-medium">
                  {t.label}
                  {o === recommended && (
                    <span className="ml-2 rounded-full bg-primary/15 px-1.5 py-px text-[10px] text-primary">
                      Recommended
                    </span>
                  )}
                </span>
                {t.detail && (
                  <span className="block text-xs text-muted-foreground">{t.detail}</span>
                )}
              </span>
            </button>
          );
        })}
      </div>
      {messageOptions.includes(choice) && (
        <Textarea
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="Guidance for the rebuild (optional) — e.g. which API or format to use"
          rows={3}
          maxLength={2000}
        />
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <DecisionCountdown runId={runId} decisionId={question.id} recommended={recommended} />
        <Button onClick={() => void submit()} disabled={busy || !choice}>
          {busy && <Loader2 className="animate-spin" />} {optionText(choice).label}
        </Button>
      </div>
    </div>
  );
}

/** The question as a dialog with "Decide later", which leaves a pinned banner and flags the tab. */
export function PlanDecisionDialog({
  run,
  question,
}: {
  run: Pick<BackgroundRun, "id" | "title">;
  question: PendingQuestion | null;
}) {
  const [open, setOpen] = useState(true);
  const [answeredId, setAnsweredId] = useState<string | null>(null);
  useEffect(() => {
    if (question && question.id !== answeredId) setOpen(true);
  }, [question, answeredId]);
  useEffect(() => {
    if (!question || question.id === answeredId || typeof document === "undefined") return;
    const prev = document.title;
    if (!prev.startsWith("(!) ")) document.title = `(!) ${prev}`;
    return () => {
      document.title = document.title.replace(/^\(!\) /, "");
    };
  }, [question, answeredId]);
  if (!question || question.id === answeredId) return null;
  const title =
    str(question.data["title"] ?? question.data["question"]) || "The run needs your decision";
  return (
    <>
      {!open && (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="sticky top-16 z-20 flex w-full items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-left text-sm text-amber-200"
        >
          <BellRing className="h-4 w-4 animate-pulse" /> {title} — answer now
        </button>
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-xl" onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{run.title}</DialogDescription>
          </DialogHeader>
          <PlanDecisionPanel
            runId={run.id}
            question={question}
            onAnswered={() => setAnsweredId(question.id)}
          />
          <div className="flex justify-start">
            <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
              Decide later
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
