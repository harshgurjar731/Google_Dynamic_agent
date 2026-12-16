/** A list of workflow executions with search, status, and bulk cancel or terminate. */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Ban, Loader2, OctagonX, RefreshCw, Search } from "lucide-react";
import { toast } from "sonner";

import { executionsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { TriStateBox } from "@/components/shared/BulkSelection";
import { ErrorState } from "@/components/ui/ErrorState";
import { StatusPill } from "@/components/ui/StatusPill";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { executionStatusIdentity, formatDuration, formatRelative } from "@/lib/status";
import type { ExecutionSummary } from "@/types";

import { isTerminalStatus } from "./live/runModel";

const STATUSES = ["all", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "TERMINATED", "TIMED_OUT"];

export function ExecutionRows({
  rows,
  selected,
  onToggle,
  showWorkflow = true,
}: {
  rows: ExecutionSummary[];
  selected: Set<string>;
  onToggle: (id: string) => void;
  showWorkflow?: boolean;
}) {
  return (
    <div className="overflow-hidden rounded-lg border border-border">
      <div className="custom-scrollbar overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-muted/40 text-left text-muted-foreground">
            <tr>
              <th className="w-8 px-2 py-2" />
              {showWorkflow && <th className="px-2 py-2 font-medium">Workflow</th>}
              <th className="px-2 py-2 font-medium">Run</th>
              <th className="px-2 py-2 font-medium">Status</th>
              <th className="px-2 py-2 font-medium">Started</th>
              <th className="px-2 py-2 text-right font-medium">Duration</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const running = !isTerminalStatus(String(r.status));
              return (
                <tr key={r.execution_id} className="border-t border-border hover:bg-accent/20">
                  <td className="px-2 py-1.5">
                    {running ? (
                      <TriStateBox
                        checked={selected.has(r.execution_id)}
                        onChange={() => onToggle(r.execution_id)}
                        label="Select run"
                      />
                    ) : null}
                  </td>
                  {showWorkflow && <td className="px-2 py-1.5 font-mono">{r.workflow_name}</td>}
                  <td className="px-2 py-1.5">
                    <Link
                      to="/workflows/$workflowName/execute"
                      params={{ workflowName: r.workflow_name }}
                      search={{ execution: r.execution_id }}
                      className="font-mono text-primary hover:underline"
                    >
                      {r.execution_id.slice(0, 18)}
                      {r.execution_id.length > 18 ? "…" : ""}
                    </Link>
                  </td>
                  <td className="px-2 py-1.5">
                    <StatusPill identity={executionStatusIdentity(String(r.status))} size="xs" />
                  </td>
                  <td className="px-2 py-1.5 text-muted-foreground">
                    {formatRelative(r.start_time)}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono">
                    {formatDuration(r.duration_ms)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function useBulkExecutionActions(onDone: () => void) {
  const cancel = useMutation({
    mutationFn: (ids: string[]) => executionsApi.cancelMany(ids),
    onSuccess: (_, ids) => {
      toast.success(`Cancel requested for ${ids.length} run(s)`);
      onDone();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const terminate = useMutation({
    mutationFn: (ids: string[]) =>
      executionsApi.terminateMany(ids, "Terminated from the dashboard"),
    onSuccess: (_, ids) => {
      toast.success(`Terminated ${ids.length} run(s)`);
      onDone();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return { cancel, terminate };
}

export function ExecutionsDashboard({ workflowName }: { workflowName?: string }) {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("all");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const filters = {
    workflow_identifier: workflowName,
    status: status === "all" ? undefined : status,
    search: q || undefined,
  };
  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: QK.executions(filters),
    queryFn: () =>
      executionsApi.list({
        page_size: 100,
        ...(workflowName ? { workflow_identifier: workflowName } : {}),
        ...(status !== "all" ? { status } : {}),
        ...(q ? { search: q } : {}),
      }),
    refetchInterval: 10_000,
  });
  const rows = useMemo(() => data?.executions ?? [], [data]);
  const done = () => {
    setSelected(new Set());
    void qc.invalidateQueries({ queryKey: ["executions"] });
  };
  const { cancel, terminate } = useBulkExecutionActions(done);
  const toggle = (id: string) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const ids = [...selected];
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 flex-1">
          <Search className="absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search runs"
            className="h-8 pl-8 text-sm"
          />
        </div>
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger className="h-8 w-40 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {STATUSES.map((s) => (
              <SelectItem key={s} value={s} className="text-xs">
                {s === "all" ? "All statuses" : executionStatusIdentity(s).label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button size="sm" variant="ghost" onClick={() => void refetch()} aria-label="Refresh">
          <RefreshCw className={isFetching ? "animate-spin" : ""} />
        </Button>
        {ids.length > 0 && (
          <>
            <Button
              size="sm"
              variant="outline"
              onClick={() => cancel.mutate(ids)}
              disabled={cancel.isPending}
            >
              {cancel.isPending ? <Loader2 className="animate-spin" /> : <Ban />} Cancel{" "}
              {ids.length}
            </Button>
            <Button
              size="sm"
              variant="destructive"
              onClick={() => terminate.mutate(ids)}
              disabled={terminate.isPending}
            >
              {terminate.isPending ? <Loader2 className="animate-spin" /> : <OctagonX />} Terminate
            </Button>
          </>
        )}
      </div>
      {error ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : isLoading ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading runs…
        </p>
      ) : rows.length ? (
        <ExecutionRows
          rows={rows}
          selected={selected}
          onToggle={toggle}
          showWorkflow={!workflowName}
        />
      ) : (
        <p className="text-sm text-muted-foreground">No runs match.</p>
      )}
    </div>
  );
}
