/**
 * `/workflows/activities`: the Activity Gallery — activities (all and pending approval), synthesis
 * of a new one as a background run, and bulk delete over the visible tab. Also exports
 * `toolPurpose` and the gallery itself, which `/tools` shares for agent tools.
 *
 * Synthesis is a background run: closing the dialog does not stop it (the global notification
 * reports the outcome), it is picked back up after leaving the page, and the task text is kept so
 * a reopened dialog can edit and retry it.
 */
import { useCallback, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { Loader2, Sparkles, Workflow, Wrench } from "lucide-react";
import { toast } from "sonner";

import { toolsApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { RunProgressCard } from "@/components/runs/RunProgress";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { ToolCard } from "@/components/tools/ToolCard";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import {
  isRebuildRun,
  synthesisKind,
  useRunOpenRequest,
  type SynthesisPurpose,
} from "@/lib/runs/synthesis";
import { useSynthesisRun } from "@/lib/runs/useSynthesisRun";
import { applySort, standardSorts, useSortKey } from "@/lib/sorting";
import { toolSource } from "@/lib/status";
import type { TrackedRun } from "@/stores/runs";
import type { Tool } from "@/types";

export const Route = createFileRoute("/workflows/activities/")({
  head: () => ({ meta: [{ title: "Activity Gallery — Agentic AI Design Patterns" }] }),
  component: ActivityGalleryPage,
});

/** Whether a Tool Service record is a workflow activity or an agent tool. */
export function toolPurpose(tool: Pick<Tool, "purpose" | "kind">): SynthesisPurpose {
  return tool.purpose === "activity" || tool.kind === "activity" ? "activity" : "tool";
}

const NOUN: Record<SynthesisPurpose, { one: string; title: string }> = {
  tool: { one: "Agent tool", title: "agent tool" },
  activity: { one: "Activity", title: "activity" },
};

const SORTS = standardSorts<Tool>(
  (t) => t.name,
  (t) => t.created_at,
);
const getId = (t: Tool) => t.id;
const getLabel = (t: Tool) => t.name;
/** Native and built-in tools ship with the platform and cannot be deleted. */
const deletable = (t: Tool) => (t.source ?? toolSource(t.id)) === "dynamic";

function SynthesizeDialog({
  purpose,
  open,
  onOpenChange,
  synth,
  task,
  setTask,
}: {
  purpose: SynthesisPurpose;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  synth: ReturnType<typeof useSynthesisRun>;
  task: string;
  setTask: (t: string) => void;
}) {
  const noun = NOUN[purpose].title;
  const run = synth.run;
  const finished = run && run.status !== "running";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Synthesize an {noun}</DialogTitle>
          <DialogDescription>
            Describe what it should do. It is written, tested against generated cases and registered
            — this keeps running if you close the dialog.
          </DialogDescription>
        </DialogHeader>
        <Textarea
          rows={5}
          value={task}
          onChange={(e) => setTask(e.target.value)}
          disabled={synth.busy}
          placeholder={
            purpose === "activity"
              ? "Validate a claim record and return the list of missing fields"
              : "Look up a company's credit rating by its registration number"
          }
        />
        {run && <RunProgressCard run={run} />}
        {finished && run.status !== "completed" && (
          <p className="text-sm text-red-400">{run.error ?? "The run did not finish."}</p>
        )}
        <DialogFooter>
          {finished && (
            <Button variant="ghost" onClick={synth.clear}>
              Start over
            </Button>
          )}
          <Button
            disabled={!task.trim() || synth.busy}
            onClick={() => void synth.start(task.trim())}
          >
            {synth.busy ? <Loader2 className="animate-spin" /> : <Sparkles />}{" "}
            {finished ? "Try again" : "Synthesize"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The gallery of one purpose: tabs (all / pending approval), cards, synthesis and bulk delete. */
export function ToolGallery({
  purpose,
  title,
  eyebrow,
  description,
}: {
  purpose: SynthesisPurpose;
  title: string;
  eyebrow: string;
  description: string;
}) {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canCreate = allowed("POST", "/api/tools/synthesize");
  const canDelete = allowed("DELETE", "/api/tools/x");
  const [tab, setTab] = useState<"all" | "pending">("all");
  const [sort, setSort] = useSortKey(purpose === "activity" ? "activities" : "tools");
  const [open, setOpen] = useState(false);
  const [task, setTask] = useState("");
  const all = useQuery({ queryKey: QK.tools(), queryFn: toolsApi.list });
  const pending = useQuery({ queryKey: QK.pendingTools(), queryFn: toolsApi.pending });
  const noun = NOUN[purpose];

  const onFinished = useCallback(
    (run: TrackedRun, watching: boolean) => {
      void qc.invalidateQueries({ queryKey: QK.tools() });
      if (!watching) return; // closed: the global notification reports it
      const r = (run.result ?? {}) as {
        name?: string;
        status?: string;
        reused?: boolean;
        message?: string;
      };
      if (run.status === "completed" && r.status !== "failed")
        toast.success(
          `${noun.one} “${r.name ?? "new"}” ${r.reused ? "already existed and was reused" : "is ready"}.`,
        );
      else
        toast.error(
          `${noun.one} “${r.name ?? task.slice(0, 40)}” failed: ${run.error ?? r.message ?? "see the run report"}`,
        );
    },
    [qc, noun.one, task],
  );
  const synth = useSynthesisRun(purpose, { watching: open, onFinished, adopt: true });
  const kind = synthesisKind(purpose);
  useRunOpenRequest(
    useCallback((r: TrackedRun) => r.kind === kind && !isRebuildRun(r), [kind]),
    useCallback(
      (r: TrackedRun) => {
        synth.attach(r.id);
        const t = (r.request as { task?: string } | null | undefined)?.task;
        if (t) setTask(t);
        setOpen(true);
      },
      [synth],
    ),
  );

  const source = tab === "all" ? all : pending;
  const list = useMemo(
    () =>
      applySort(
        (source.data ?? []).filter((t) => toolPurpose(t) === purpose),
        SORTS,
        sort,
      ),
    [source.data, purpose, sort],
  );
  const pendingCount = (pending.data ?? []).filter((t) => toolPurpose(t) === purpose).length;
  // The visible tab's list is what can be selected and deleted.
  const selection = useBulkSelection(list, getId, deletable, getLabel, canDelete);
  const bulk = useBulkDelete({
    noun: noun.title,
    deleteOne: toolsApi.remove,
    invalidate: [QK.tools()],
    selection,
  });
  const Icon = purpose === "activity" ? Workflow : Wrench;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={eyebrow}
        title={title}
        description={description}
        actions={
          canCreate && (
            <Button onClick={() => setOpen(true)}>
              {synth.busy ? <Loader2 className="animate-spin" /> : <Sparkles />}{" "}
              {synth.busy ? "Synthesizing…" : `Synthesize ${noun.title}`}
            </Button>
          )
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Tabs value={tab} onValueChange={(v) => setTab(v as "all" | "pending")}>
          <TabsList>
            <TabsTrigger value="all">All</TabsTrigger>
            <TabsTrigger value="pending">
              Pending approval{" "}
              {pendingCount ? (
                <span className="ml-1.5 rounded-full bg-amber-500/20 px-1.5 text-[10px] text-amber-300">
                  {pendingCount}
                </span>
              ) : null}
            </TabsTrigger>
          </TabsList>
        </Tabs>
        <SortSelect options={SORTS} value={sort} onChange={setSort} />
      </div>
      <BulkActionBar
        selection={selection}
        noun={noun.title}
        onDelete={bulk.run}
        deleting={bulk.running}
      />
      {source.isLoading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-36" />
          ))}
        </div>
      ) : source.error ? (
        <ErrorState error={source.error} onRetry={() => void source.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Icon />}
          title={purpose === "activity" ? "No activities found" : "No tools found"}
          description={
            tab === "pending"
              ? "Nothing is waiting for approval."
              : `Synthesize one, or let a build create them.`
          }
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((t) => (
            <SelectableItem key={t.id} selection={selection} id={t.id} item={t}>
              <ToolCard tool={t} className="h-full" />
            </SelectableItem>
          ))}
        </div>
      )}
      <SynthesizeDialog
        purpose={purpose}
        open={open}
        onOpenChange={setOpen}
        synth={synth}
        task={task}
        setTask={setTask}
      />
    </div>
  );
}

function ActivityGalleryPage() {
  return (
    <ToolGallery
      purpose="activity"
      eyebrow="Build"
      title="Activity Gallery"
      description="The code each workflow step runs: one tested function per step, reused across workflows and versioned when it changes."
    />
  );
}
