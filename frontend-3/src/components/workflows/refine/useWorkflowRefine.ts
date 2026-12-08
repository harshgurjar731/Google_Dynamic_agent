/**
 * Everything the refine workspace needs: the workflow, the conversation of proposals, what is
 * previewed and focused, and the actions on them.
 *
 * Proposing never changes the workflow. A direct edit (`revisionsApi.propose` with operations) is
 * applied deterministically at once into a proposal; an instruction runs as a `workflow_refine`
 * background run with live progress, and when it ends its recorded revision is loaded and
 * previewed. Only apply, restore and undo write, and each refreshes the workflow, validation,
 * versions and suggestions. A previewed proposal that stops being open leaves preview mode.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { revisionsApi } from "@/api/revisions";
import { runsApi } from "@/api/runs";
import { trackStartedRun } from "@/lib/runs/connections";
import { useRunsStore, type TrackedRun } from "@/stores/runs";
import type { RevisionOperation, WorkflowDefinition, WorkflowRevision } from "@/types";

/** The newest workflow_refine run for this workflow, so a reload re-attaches to it. */
export function newestRefineRun(runs: Record<string, TrackedRun>, name: string): TrackedRun | null {
  return (
    Object.values(runs)
      .filter(
        (r) =>
          r.kind === "workflow_refine" &&
          (r.request?.["workflow_name"] === name || r.title.includes(name)),
      )
      .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))[0] ?? null
  );
}

export function useWorkflowRefine({
  name,
  executionId,
  origin = "editor",
}: {
  name: string;
  executionId?: string | null | undefined;
  origin?: "editor" | "planner";
}) {
  const qc = useQueryClient();
  const workflow = useQuery({
    queryKey: ["workflow", name],
    queryFn: () => workflowsApi.get(name),
  });
  const catalog = useQuery({
    queryKey: ["builder-catalog"],
    queryFn: workflowsApi.builderCatalog,
    staleTime: 30_000,
  });
  const validation = useQuery({
    queryKey: ["workflow-validation", name, workflow.data?.updated_at ?? workflow.dataUpdatedAt],
    queryFn: () => workflowsApi.validate(workflow.data as WorkflowDefinition),
    enabled: !!workflow.data,
  });
  const revisions = useQuery({
    queryKey: ["workflow-revisions", name],
    queryFn: () => revisionsApi.list(name),
  });
  const suggestions = useQuery({
    queryKey: ["workflow-revision-suggestions", name],
    queryFn: () => revisionsApi.suggestions(name),
  });
  const versions = useQuery({
    queryKey: ["workflow-versions", name],
    queryFn: () => revisionsApi.versions(name),
  });

  const runs = useRunsStore((s) => s.runs);
  const [runId, setRunId] = useState<string | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [focus, setFocus] = useState<string[]>([]);
  const [busy, setBusy] = useState<
    null | "propose" | "apply" | "discard" | "restore" | "undo" | "publish"
  >(null);

  // Re-attach to a refine run still going after a reload.
  useEffect(() => {
    if (runId) return;
    const r = newestRefineRun(runs, name);
    if (r?.status === "running") setRunId(r.id);
  }, [runs, name, runId]);

  const run = runId ? (runs[runId] ?? null) : null;

  const refreshAll = useCallback(async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["workflow", name] }),
      qc.invalidateQueries({ queryKey: ["workflow-validation", name] }),
      qc.invalidateQueries({ queryKey: ["workflow-revisions", name] }),
      qc.invalidateQueries({ queryKey: ["workflow-revision-suggestions", name] }),
      qc.invalidateQueries({ queryKey: ["workflow-versions", name] }),
    ]);
  }, [qc, name]);

  // When the refine run ends, load its revision and preview it.
  useEffect(() => {
    if (!run || run.status === "running") return;
    const revisionId = (run.result as Record<string, unknown> | undefined)?.["revision_id"];
    void qc.invalidateQueries({ queryKey: ["workflow-revisions", name] }).then(() => {
      if (typeof revisionId === "string") setPreviewId(revisionId);
    });
    if (run.status === "failed" && run.error)
      toast.error(`Could not prepare the change: ${run.error}`);
    setRunId(null);
  }, [run, name, qc]);

  const list = useMemo(
    () =>
      [...(revisions.data ?? [])].sort((a, b) =>
        (a.created_at ?? "").localeCompare(b.created_at ?? ""),
      ),
    [revisions.data],
  );
  const preview = useMemo(() => list.find((r) => r.id === previewId) ?? null, [list, previewId]);

  // A previewed proposal that is no longer open (applied elsewhere, superseded) leaves preview mode.
  useEffect(() => {
    if (preview && preview.status !== "proposed") setPreviewId(null);
  }, [preview]);

  const instruct = useCallback(
    async (instruction: string) => {
      const text = instruction.trim();
      if (!text && !executionId) return;
      setBusy("propose");
      try {
        const started = await runsApi.startWorkflowRefine({
          workflow_name: name,
          instruction: text,
          focus_step_ids: focus,
          origin,
          execution_id: executionId ?? null,
        });
        trackStartedRun(started, { seen: true });
        setRunId(started.id);
        setFocus([]);
      } catch (e) {
        toast.error(`Could not prepare the change: ${errorMessage(e)}`);
      } finally {
        setBusy(null);
      }
    },
    [name, focus, origin, executionId],
  );

  /** A direct edit from the canvas: still a proposal, reviewed like any other. */
  const edit = useCallback(
    async (instruction: string, operations: RevisionOperation[]) => {
      setBusy("propose");
      try {
        const rev = await revisionsApi.propose(name, { instruction, operations, origin });
        await qc.invalidateQueries({ queryKey: ["workflow-revisions", name] });
        setPreviewId(rev.id);
      } catch (e) {
        toast.error(`Could not prepare the change: ${errorMessage(e)}`);
      } finally {
        setBusy(null);
      }
    },
    [name, origin, qc],
  );

  const apply = useCallback(
    async (rev: WorkflowRevision, allowErrors = false) => {
      setBusy("apply");
      try {
        const r = await revisionsApi.apply(name, rev.id, allowErrors);
        toast.success(`Applied — version ${r.version_no}`);
        setPreviewId(null);
        await refreshAll();
      } catch (e) {
        toast.error(errorMessage(e));
      } finally {
        setBusy(null);
      }
    },
    [name, refreshAll],
  );

  const discard = useCallback(
    async (rev: WorkflowRevision) => {
      setBusy("discard");
      try {
        await revisionsApi.discard(name, rev.id);
        if (previewId === rev.id) setPreviewId(null);
        await qc.invalidateQueries({ queryKey: ["workflow-revisions", name] });
      } catch (e) {
        toast.error(errorMessage(e));
      } finally {
        setBusy(null);
      }
    },
    [name, previewId, qc],
  );

  const restore = useCallback(
    async (versionNo: number) => {
      setBusy("restore");
      try {
        await revisionsApi.restore(name, versionNo);
        toast.success(`Restored version ${versionNo}`);
        await refreshAll();
      } catch (e) {
        toast.error(errorMessage(e));
      } finally {
        setBusy(null);
      }
    },
    [name, refreshAll],
  );

  const undo = useCallback(async () => {
    setBusy("undo");
    try {
      const r = await revisionsApi.undo(name);
      toast.success(`Reverted to version ${r.version_no}`);
      await refreshAll();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }, [name, refreshAll]);

  const publish = useCallback(async () => {
    setBusy("publish");
    try {
      await workflowsApi.publish(name);
      toast.success("Published");
      await qc.invalidateQueries({ queryKey: ["workflows"] });
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }, [name, qc]);

  const toggleFocus = useCallback(
    (stepId: string) =>
      setFocus((f) => (f.includes(stepId) ? f.filter((x) => x !== stepId) : [...f, stepId])),
    [],
  );

  return {
    name,
    origin,
    executionId: executionId ?? null,
    workflow: workflow.data ?? null,
    workflowError: workflow.error,
    loading: workflow.isLoading,
    catalog: catalog.data ?? null,
    validation: validation.data ?? null,
    issues: validation.data?.issues ?? [],
    revisions: list,
    suggestions: suggestions.data ?? [],
    versions: versions.data?.versions ?? [],
    canUndo: versions.data?.can_undo ?? false,
    run,
    preview,
    previewId,
    setPreviewId,
    focus,
    setFocus,
    toggleFocus,
    busy,
    instruct,
    edit,
    apply,
    discard,
    restore,
    undo,
    publish,
  };
}

export type WorkflowRefine = ReturnType<typeof useWorkflowRefine>;
