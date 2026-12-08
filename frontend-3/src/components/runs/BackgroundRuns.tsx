/**
 * The app-level owner of background runs, mounted once in the shell: reattaches to runs still
 * going, picks up runs started in other tabs, refreshes the lists a finished run changed and
 * announces each finish. A dialog watching a synthesis reports its own outcome (no duplicate toast).
 */
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { QK } from "@/api/queryKeys";
import { runsApi, type BackgroundRun } from "@/api/runs";
import { useCurrentUser } from "@/lib/auth";
import { connectRun, mergeServerRuns, onRunFinished } from "@/lib/runs/connections";
import { isRebuildRun } from "@/lib/runs/synthesis";
import { useRunsStore } from "@/stores/runs";

import { runKindMeta, runOutputName, useOpenRun } from "./runMeta";

const INVALIDATES: Record<string, ReadonlyArray<readonly unknown[]>> = {
  agent: [QK.agents()],
  agent_evaluate: [QK.agents()],
  tool_synthesis: [QK.tools(), QK.builderCatalog()],
  activity_synthesis: [QK.tools(), QK.builderCatalog(), ["workflow"]],
  workflow_plan: [["workflows"], ["workflow"]],
  workflow_refine: [["workflows"], ["workflow"]],
  workflow_verify: [["workflow"]],
};

/** A run that built but whose checks or scenarios did not all pass is reported as a draft. */
function isDraft(run: BackgroundRun): boolean {
  const r = run.result as Record<string, unknown> | null | undefined;
  if (!r || typeof r !== "object") return false;
  return (
    r["draft"] === true ||
    r["verified"] === false ||
    r["all_passed"] === false ||
    r["status"] === "pending_approval"
  );
}

export function BackgroundRuns() {
  const user = useCurrentUser();
  const qc = useQueryClient();
  const open = useOpenRun();

  const { data } = useQuery({
    queryKey: QK.runs({ scope: "shell" }),
    queryFn: () => runsApi.list({ limit: 30 }),
    enabled: !!user,
    refetchInterval: 15_000,
    refetchOnWindowFocus: true,
  });

  useEffect(() => {
    if (data) mergeServerRuns(data);
  }, [data]);

  // Reconnect every run still running at the last load.
  useEffect(() => {
    if (!user) return;
    for (const run of Object.values(useRunsStore.getState().runs))
      if (run.status === "running") connectRun(run.id);
  }, [user]);

  useEffect(
    () =>
      onRunFinished((run, seen) => {
        for (const key of INVALIDATES[run.kind] ?? []) void qc.invalidateQueries({ queryKey: key });
        if (isRebuildRun(run)) void qc.invalidateQueries({ queryKey: ["workflow"] });
        if (seen) return;
        const meta = runKindMeta(run.kind);
        const name = runOutputName(run);
        const action = { label: "Open", onClick: () => open(run) };
        if (run.status === "completed") {
          if (isDraft(run))
            toast.warning(
              `${meta.label} saved as a draft${name ? `: ${name}` : ""} — not every check passed.`,
              { action },
            );
          else toast.success(`${meta.label} finished${name ? `: ${name}` : ""}.`, { action });
        } else if (run.status === "failed") {
          toast.error(`${meta.label} failed${run.error ? `: ${run.error}` : "."}`, { action });
        } else if (run.status === "cancelled") {
          toast(`${meta.label} was cancelled.`);
        }
      }),
    [qc, open],
  );

  return null;
}
