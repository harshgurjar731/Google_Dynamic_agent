/**
 * The deployment log viewer and history. `DeploymentLog` polls while the deployment runs; its query
 * key is shared with `CommandRunOutput`, which therefore reads the status already fetched.
 */
import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";

import { errorMessage } from "@/api/client";
import { deploymentRunning, remoteServersApi, type Deployment } from "@/api/remoteServers";

import { DeploymentStatusBadge, timeAgo } from "./status";

export const deploymentKey = (id: number | string | null | undefined) =>
  ["remote-deployment", String(id ?? "")] as const;

export function useDeployment(id: number | string | null | undefined) {
  return useQuery({
    queryKey: deploymentKey(id),
    queryFn: () => remoteServersApi.deployment(id!),
    enabled: id != null && id !== "",
    refetchInterval: (q) => (deploymentRunning(q.state.data) || !q.state.data ? 1500 : false),
  });
}

export function LogBox({ log, running }: { log: string; running?: boolean | undefined }) {
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [log]);
  return (
    <pre
      ref={ref}
      className="max-h-[420px] min-h-[120px] overflow-auto rounded-md border border-border bg-black/60 p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-zinc-200"
    >
      {log || (running ? "Waiting for output…" : "No output.")}
    </pre>
  );
}

export function DeploymentLog({ id, title }: { id: number | string; title?: string | undefined }) {
  const q = useDeployment(id);
  const d = q.data;
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (!d) return <p className="text-sm text-red-400">{errorMessage(q.error)}</p>;
  const running = deploymentRunning(d);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {running && <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />}
        <span className="font-medium">{title ?? `${d.kind} · ${d.target}`}</span>
        <DeploymentStatusBadge status={d.status} />
        <span className="ml-auto text-xs text-muted-foreground">{timeAgo(d.created_at)}</span>
      </div>
      {d.error && <p className="text-sm text-red-400">{d.error}</p>}
      <LogBox log={d.log ?? ""} running={running} />
    </div>
  );
}

export function DeploymentHistory({
  deployments,
  onOpen,
  selected,
}: {
  deployments: Deployment[];
  onOpen?: ((d: Deployment) => void) | undefined;
  selected?: number | string | null | undefined;
}) {
  if (!deployments.length)
    return <p className="text-sm text-muted-foreground">No deployments yet.</p>;
  return (
    <ul className="divide-y divide-border rounded-md border border-border">
      {deployments.map((d) => (
        <li key={d.id}>
          <button
            type="button"
            className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-muted/40 ${String(selected) === String(d.id) ? "bg-muted/50" : ""}`}
            onClick={() => onOpen?.(d)}
          >
            <span className="w-20 shrink-0 text-xs text-muted-foreground">{d.kind}</span>
            <span className="min-w-0 flex-1 truncate font-mono text-xs">{d.target}</span>
            {d.server_name && (
              <span className="text-xs text-muted-foreground">{d.server_name}</span>
            )}
            <DeploymentStatusBadge status={d.status} />
            <span className="w-20 text-right text-xs text-muted-foreground">
              {timeAgo(d.created_at)}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
