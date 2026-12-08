/**
 * Pieces shared by the remote-server workflow panels: the workflows unpacked on an SSH server, a
 * followed command log with cancel, and key/value rows for env and build arguments.
 */
import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, Square, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { deploymentRunning, remoteServersApi, type ServerId } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import { deploymentKey, LogBox, useDeployment } from "./Deployments";
import { DeploymentStatusBadge } from "./status";

export const remoteWorkflowsKey = (serverId: ServerId) =>
  ["remote-servers", String(serverId), "remote-workflows"] as const;

export function useRemoteWorkflows(serverId: ServerId, enabled = true) {
  return useQuery({
    queryKey: remoteWorkflowsKey(serverId),
    queryFn: () => remoteServersApi.remoteWorkflows(serverId),
    enabled,
    staleTime: 15_000,
  });
}

export function RemoteWorkflowSelect({
  serverId,
  value,
  onChange,
  placeholder = "Choose a workflow",
}: {
  serverId: ServerId;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) {
  const q = useRemoteWorkflows(serverId);
  const rows = q.data?.workflows ?? [];
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger>
        <SelectValue
          placeholder={
            q.isLoading ? "Loading…" : rows.length ? placeholder : "Nothing deployed yet"
          }
        />
      </SelectTrigger>
      <SelectContent>
        {rows.map((w) => {
          const up = w.containers.filter((c) => c.state === "running").length;
          return (
            <SelectItem key={w.name} value={w.name}>
              {w.name}{" "}
              <span className="text-muted-foreground">
                · {up ? `${up} container${up === 1 ? "" : "s"} up` : "not running"}
              </span>
            </SelectItem>
          );
        })}
      </SelectContent>
    </Select>
  );
}

/** Follows a command's deployment log, with cancel. */
export function CommandRunOutput({
  deploymentId,
  onDone,
}: {
  deploymentId: number | string;
  onDone?: (() => void) | undefined;
}) {
  const qc = useQueryClient();
  const q = useDeployment(deploymentId);
  const d = q.data;
  const running = deploymentRunning(d);
  const cancel = async () => {
    try {
      await remoteServersApi.cancelCommand(deploymentId);
      toast.success("Cancelling…");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      // The command may already have ended: read it again either way.
      void qc.invalidateQueries({ queryKey: deploymentKey(deploymentId) });
    }
  };
  const ended = !!d && !running;
  const notified = useRef(false);
  useEffect(() => {
    if (ended && !notified.current) {
      notified.current = true;
      onDone?.();
    }
  }, [ended, onDone]);
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-sm">
        {running ? <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" /> : null}
        {d && <DeploymentStatusBadge status={d.status} />}
        {d?.error && <span className="truncate text-xs text-red-400">{d.error}</span>}
        {running && (
          <Button size="sm" variant="outline" className="ml-auto h-7" onClick={() => void cancel()}>
            <Square /> Cancel
          </Button>
        )}
      </div>
      <LogBox log={d?.log ?? ""} running={running || !d} />
    </div>
  );
}

export interface KeyValueRow {
  key: string;
  value: string;
}

export const rowsToRecord = (rows: KeyValueRow[]): Record<string, string> =>
  Object.fromEntries(rows.filter((r) => r.key.trim()).map((r) => [r.key.trim(), r.value]));

export function KeyValueRows({
  rows,
  onChange,
  keyPlaceholder = "KEY",
  valuePlaceholder = "value",
  secret,
}: {
  rows: KeyValueRow[];
  onChange: (rows: KeyValueRow[]) => void;
  keyPlaceholder?: string;
  valuePlaceholder?: string;
  secret?: boolean | undefined;
}) {
  const set = (i: number, patch: Partial<KeyValueRow>) =>
    onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-1.5">
      {rows.map((r, i) => (
        <div key={i} className="flex gap-1.5">
          <Input
            className="w-1/3 font-mono text-xs"
            placeholder={keyPlaceholder}
            value={r.key}
            onChange={(e) => set(i, { key: e.target.value })}
          />
          <Input
            className="flex-1 font-mono text-xs"
            type={secret ? "password" : "text"}
            placeholder={valuePlaceholder}
            value={r.value}
            onChange={(e) => set(i, { value: e.target.value })}
          />
          <Button
            size="icon"
            variant="ghost"
            className="h-9 w-9"
            aria-label="Remove"
            onClick={() => onChange(rows.filter((_, j) => j !== i))}
          >
            <Trash2 />
          </Button>
        </div>
      ))}
      <Button size="sm" variant="ghost" onClick={() => onChange([...rows, { key: "", value: "" }])}>
        <Plus /> Add
      </Button>
    </div>
  );
}
