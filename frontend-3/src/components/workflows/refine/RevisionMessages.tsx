/**
 * The turns of a refine conversation. Each proposal is a reviewable change with Apply and
 * Discard; nothing is applied without the user pressing Apply.
 */
import { useState, type ReactNode } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Eye,
  EyeOff,
  Loader2,
  Minus,
  Pencil,
  Plus,
  Sparkles,
  Target,
  Trash2,
  User,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { RevisionDiff, RevisionValidation, WorkflowRevision } from "@/types";

import { Prose } from "../result/ExecutionResult";
import { FixPlanList, RefineRunTurn } from "./FixPlanProgress";

function isDiff(d: WorkflowRevision["diff"]): d is RevisionDiff {
  return !!d && "stats" in d;
}
function isValidation(v: WorkflowRevision["validation"]): v is RevisionValidation {
  return !!v && "issues" in v;
}

export function FocusChips({
  ids,
  onRemove,
}: {
  ids: string[];
  onRemove?: ((id: string) => void) | undefined;
}) {
  if (!ids.length) return null;
  return (
    <div className="flex flex-wrap gap-1">
      {ids.map((id) => (
        <span
          key={id}
          className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-px font-mono text-[11px] text-primary"
        >
          <Target className="h-3 w-3" /> {id}
          {onRemove && (
            <button type="button" onClick={() => onRemove(id)} aria-label={`Stop focusing ${id}`}>
              ×
            </button>
          )}
        </span>
      ))}
    </div>
  );
}

export function UserTurn({
  text,
  focus,
  planner,
}: {
  text: string;
  focus: string[];
  planner?: boolean;
}) {
  return (
    <div className="flex justify-end gap-2">
      <div className="max-w-[85%] space-y-1 rounded-xl bg-primary/15 px-3 py-2 text-sm">
        {planner && (
          <p className="text-[10px] tracking-wide text-muted-foreground uppercase">
            From the planner
          </p>
        )}
        <p className="whitespace-pre-wrap">{text || "Fix the last failed run."}</p>
        <FocusChips ids={focus} />
      </div>
      <span className="mt-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted">
        <User className="h-3.5 w-3.5" />
      </span>
    </div>
  );
}

export function AssistantAvatar() {
  return (
    <span className="mt-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary/20 text-primary">
      <Sparkles className="h-3.5 w-3.5" />
    </span>
  );
}

export function AssistantShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex gap-2">
      <AssistantAvatar />
      <div className="max-w-[92%] min-w-0 flex-1 space-y-2 rounded-xl border border-border bg-card/50 px-3 py-2.5">
        {children}
      </div>
    </div>
  );
}

export function PendingTurn({ runId }: { runId: string }) {
  return (
    <AssistantShell>
      <RefineRunTurn runId={runId} />
    </AssistantShell>
  );
}

export function StatChip({
  icon: Icon,
  n,
  label,
  tone,
}: {
  icon: typeof Plus;
  n: number;
  label: string;
  tone: string;
}) {
  if (!n) return null;
  return (
    <span
      className={cn("inline-flex items-center gap-1 rounded-full px-2 py-px text-[11px]", tone)}
    >
      <Icon className="h-3 w-3" /> {n} {label}
    </span>
  );
}

export function DiffStats({ diff }: { diff: RevisionDiff }) {
  const s = diff.stats;
  return (
    <div className="flex flex-wrap gap-1">
      <StatChip icon={Plus} n={s.added} label="added" tone="bg-emerald-500/15 text-emerald-300" />
      <StatChip icon={Pencil} n={s.modified} label="changed" tone="bg-sky-500/15 text-sky-300" />
      <StatChip icon={Minus} n={s.removed} label="removed" tone="bg-red-500/15 text-red-300" />
      <StatChip
        icon={ChevronRight}
        n={s.edges}
        label="link(s)"
        tone="bg-muted text-muted-foreground"
      />
      <StatChip icon={Pencil} n={s.inputs} label="input(s)" tone="bg-muted text-muted-foreground" />
    </div>
  );
}

export function ValidationDelta({ validation }: { validation: RevisionValidation }) {
  const fixedErrors = validation.resolved.filter((i) => i.severity === "error").length;
  const newErrors = validation.introduced.filter((i) => i.severity === "error");
  if (!fixedErrors && !newErrors.length) return null;
  return (
    <div className="space-y-1 text-xs">
      {fixedErrors > 0 && (
        <p className="flex items-center gap-1 text-emerald-300">
          <Check className="h-3.5 w-3.5" /> Fixes {fixedErrors} problem(s)
        </p>
      )}
      {newErrors.length > 0 && (
        <div className="text-amber-300">
          <p className="flex items-center gap-1">
            <AlertTriangle className="h-3.5 w-3.5" /> Introduces {newErrors.length} problem(s)
          </p>
          <ul className="list-disc pl-5 text-[11px]">
            {newErrors.slice(0, 5).map((i, n) => (
              <li key={n}>{i.message}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function FieldValue({ value }: { value: unknown }) {
  const text =
    value === null || value === undefined || value === ""
      ? "—"
      : typeof value === "string"
        ? value
        : JSON.stringify(value);
  return <code className="rounded bg-muted/60 px-1 py-px text-[11px] break-all">{text}</code>;
}

export function DiffRow({
  kind,
  title,
  children,
}: {
  kind: "added" | "removed" | "changed" | "other";
  title: ReactNode;
  children?: ReactNode;
}) {
  const tone = {
    added: "border-l-emerald-500",
    removed: "border-l-red-500",
    changed: "border-l-sky-500",
    other: "border-l-border",
  }[kind];
  return (
    <li className={cn("border-l-2 py-1 pl-2", tone)}>
      <p className="text-xs font-medium">{title}</p>
      {children}
    </li>
  );
}

export function DiffList({ diff }: { diff: RevisionDiff }) {
  return (
    <ul className="space-y-1">
      {diff.steps_added.map((id) => (
        <DiffRow
          key={`a-${id}`}
          kind="added"
          title={
            <>
              Adds step <span className="font-mono">{id}</span>
            </>
          }
        />
      ))}
      {diff.steps_removed.map((id) => (
        <DiffRow
          key={`r-${id}`}
          kind="removed"
          title={
            <>
              Removes step <span className="font-mono">{id}</span>
            </>
          }
        />
      ))}
      {diff.steps_modified.map((m) => (
        <DiffRow
          key={`m-${m.step_id}`}
          kind="changed"
          title={
            <>
              Changes <span className="font-mono">{m.step_id}</span>
            </>
          }
        >
          <ul className="mt-0.5 space-y-0.5">
            {m.changes.map((c) => (
              <li
                key={c.field}
                className="flex flex-wrap items-center gap-1 text-[11px] text-muted-foreground"
              >
                <span className="font-mono">{c.field}</span>: <FieldValue value={c.before} /> →{" "}
                <FieldValue value={c.after} />
              </li>
            ))}
          </ul>
        </DiffRow>
      ))}
      {diff.edges_added.map(([a, b]) => (
        <DiffRow
          key={`ea-${a}-${b}`}
          kind="added"
          title={
            <span className="font-mono">
              {a} → {b}
            </span>
          }
        />
      ))}
      {diff.edges_removed.map(([a, b]) => (
        <DiffRow
          key={`er-${a}-${b}`}
          kind="removed"
          title={
            <span className="font-mono line-through">
              {a} → {b}
            </span>
          }
        />
      ))}
      {diff.entry_step.before !== diff.entry_step.after && (
        <DiffRow kind="other" title="Entry step">
          <p className="text-[11px] text-muted-foreground">
            <FieldValue value={diff.entry_step.before} /> →{" "}
            <FieldValue value={diff.entry_step.after} />
          </p>
        </DiffRow>
      )}
      {diff.description.before !== diff.description.after && (
        <DiffRow kind="other" title="Description updated" />
      )}
      {[
        ...diff.inputs.added.map((n) => ["added", n]),
        ...diff.inputs.removed.map((n) => ["removed", n]),
        ...diff.inputs.modified.map((n) => ["changed", n]),
      ].map(([k, n]) => (
        <DiffRow
          key={`i-${k}-${n}`}
          kind={k as "added" | "removed" | "changed"}
          title={
            <>
              Input <span className="font-mono">{n}</span> {k}
            </>
          }
        />
      ))}
    </ul>
  );
}

export function Notes({ notes }: { notes: string[] }) {
  if (!notes.length) return null;
  return (
    <ul className="list-disc space-y-0.5 pl-5 text-[11px] text-muted-foreground">
      {notes.map((n, i) => (
        <li key={i}>{n}</li>
      ))}
    </ul>
  );
}

export interface ProposalHandlers {
  previewId: string | null;
  onPreview: (id: string | null) => void;
  onApply: (rev: WorkflowRevision, allowErrors?: boolean) => void;
  onDiscard: (rev: WorkflowRevision) => void;
  busy: string | null;
}

export function ProposalActions({
  rev,
  handlers,
}: {
  rev: WorkflowRevision;
  handlers: ProposalHandlers;
}) {
  const previewing = handlers.previewId === rev.id;
  const newErrors = isValidation(rev.validation)
    ? rev.validation.introduced.some((i) => i.severity === "error")
    : false;
  return (
    <div className="flex flex-wrap gap-1.5 pt-1">
      <Button size="sm" onClick={() => handlers.onApply(rev, newErrors)} disabled={!!handlers.busy}>
        {handlers.busy === "apply" ? <Loader2 className="animate-spin" /> : <Check />}{" "}
        {newErrors ? "Apply anyway" : "Apply"}
      </Button>
      <Button
        size="sm"
        variant="outline"
        onClick={() => handlers.onPreview(previewing ? null : rev.id)}
      >
        {previewing ? <EyeOff /> : <Eye />} {previewing ? "Hide preview" : "Preview"}
      </Button>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => handlers.onDiscard(rev)}
        disabled={!!handlers.busy}
      >
        <Trash2 /> Discard
      </Button>
    </div>
  );
}

export function ProposalCard({
  rev,
  handlers,
}: {
  rev: WorkflowRevision;
  handlers: ProposalHandlers;
}) {
  const [open, setOpen] = useState(rev.status === "proposed");
  const diff = isDiff(rev.diff) ? rev.diff : null;
  return (
    <div className="space-y-2">
      {rev.summary && <Prose text={rev.summary} className="text-sm" />}
      {diff && <DiffStats diff={diff} />}
      {isValidation(rev.validation) && <ValidationDelta validation={rev.validation} />}
      {diff && (
        <button
          type="button"
          className="flex items-center gap-1 text-xs text-muted-foreground"
          onClick={() => setOpen((o) => !o)}
        >
          {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />} All
          changes
        </button>
      )}
      {open && diff && <DiffList diff={diff} />}
      {rev.plan?.items && rev.plan.items.length > 0 && <FixPlanList items={rev.plan.items} />}
      <Notes notes={rev.notes} />
      {rev.status === "proposed" && <ProposalActions rev={rev} handlers={handlers} />}
    </div>
  );
}

const STATUS_TEXT: Record<string, string> = {
  applied: "Applied",
  discarded: "Discarded",
  superseded: "Superseded by a later change",
  failed: "Could not produce a change",
};

export function AssistantTurn({
  rev,
  handlers,
}: {
  rev: WorkflowRevision;
  handlers: ProposalHandlers;
}) {
  return (
    <AssistantShell>
      {rev.status === "needs_clarification" ? (
        <Prose
          text={rev.clarification || "Could you say more about what to change?"}
          className="text-sm"
        />
      ) : rev.status === "failed" ? (
        <p className="text-sm text-red-300">{rev.error || STATUS_TEXT["failed"]}</p>
      ) : (
        <ProposalCard rev={rev} handlers={handlers} />
      )}
      {rev.status !== "proposed" &&
        rev.status !== "needs_clarification" &&
        rev.status !== "failed" && (
          <p className="text-[11px] text-muted-foreground">
            {STATUS_TEXT[rev.status] ?? rev.status}
            {rev.applied_version ? ` · version ${rev.applied_version}` : ""}
          </p>
        )}
    </AssistantShell>
  );
}
