/**
 * Deploys a workflow package to an SSH remote server and runs it there. The deploy stages are shown
 * live from the deployment log: the backend writes "▶ <stage>" when each one starts.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, Circle, Loader2, Plus, Rocket, Trash2, XCircle } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { deploymentRunning, remoteServersApi, type Deployment } from "@/api/remoteServers";
import { RunOnServerPanel } from "@/components/remote-servers/RunOnServerPanel";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";

const ACTIONS: Array<{ value: string; label: string; detail: string }> = [
  {
    value: "full",
    label: "Deploy and start",
    detail: "Upload, write .env, build and start the worker, then wait for it to poll Temporal.",
  },
  {
    value: "bootstrap_compose",
    label: "Deploy and start (no wait)",
    detail: "Same, without waiting for the worker.",
  },
  {
    value: "bootstrap",
    label: "Bootstrap only",
    detail: "Upload and run the bootstrap script without Docker.",
  },
  { value: "upload", label: "Upload only", detail: "Upload and write .env; start nothing." },
];

interface Stage {
  key: string;
  label: string;
  /** Recognises the log line the backend writes when the stage starts. */
  match: RegExp;
}

const BASE_STAGES: Stage[] = [
  { key: "package", label: "Package", match: /▶ Packaging workflow/ },
  { key: "connect", label: "Connect", match: /▶ Connecting to/ },
  { key: "upload", label: "Upload", match: /▶ Uploading package\.zip/ },
  { key: "extract", label: "Extract", match: /▶ Extracting/ },
  { key: "env", label: "Write .env", match: /▶ Writing \.env/ },
];

export function stagesFor(action: string): Stage[] {
  const stages = [...BASE_STAGES];
  if (action === "full" || action === "bootstrap_compose")
    stages.push({ key: "start", label: "Start worker", match: /▶ Start worker/ });
  if (action === "bootstrap")
    stages.push({ key: "bootstrap", label: "Bootstrap", match: /▶ Bootstrap/ });
  if (action === "full")
    stages.push({ key: "wait", label: "Worker polling", match: /▶ Waiting up to/ });
  return stages;
}

/** The index of the last stage whose start line appears in the log (-1 for none). */
export function reachedStage(stages: Stage[], log: string): number {
  let reached = -1;
  stages.forEach((s, i) => {
    if (s.match.test(log)) reached = i;
  });
  return reached;
}

function StageList({
  stages,
  deployment,
}: {
  stages: Stage[];
  deployment: Deployment | undefined;
}) {
  const log = deployment?.log ?? "";
  const reached = reachedStage(stages, log);
  const status = deployment?.status ?? "running";
  return (
    <ol className="space-y-1">
      {stages.map((s, i) => {
        const done = i < reached || (i === reached && status === "succeeded");
        const failed = i === reached && status === "failed";
        const active = i === reached && (status === "running" || status === "queued");
        return (
          <li
            key={s.key}
            className={cn(
              "flex items-center gap-2 text-sm",
              i > reached && "text-muted-foreground",
            )}
          >
            {done ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            ) : failed ? (
              <XCircle className="h-4 w-4 text-red-400" />
            ) : active ? (
              <Loader2 className="h-4 w-4 animate-spin text-primary" />
            ) : (
              <Circle className="h-4 w-4" />
            )}
            {s.label}
          </li>
        );
      })}
    </ol>
  );
}

interface EnvRow {
  key: string;
  value: string;
}

/** Rows with a key and a value; a blank value keeps the server's earlier .env answer. */
export function rowsToRecord(rows: EnvRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const r of rows) {
    const k = r.key.trim();
    if (k && r.value.trim()) out[k] = r.value.trim();
  }
  return out;
}

export function DeployAndRunPanel({
  workflowName,
  env: presetEnv,
  sql,
}: {
  workflowName: string;
  /** Answers from the setup form; sent with the deploy and then cleared. */
  env?: Record<string, string> | undefined;
  sql?:
    { mode?: "container" | "external"; url?: string | null; seed_sql?: string | null } | undefined;
}) {
  const servers = useQuery({
    queryKey: ["remote-servers", "workflow"],
    queryFn: () => remoteServersApi.list("workflow"),
  });
  const sshServers = useMemo(
    () => (servers.data ?? []).filter((s) => s.transport === "ssh"),
    [servers.data],
  );
  const [serverId, setServerId] = useState("");
  const [action, setAction] = useState("full");
  const [noCache, setNoCache] = useState(false);
  const [rows, setRows] = useState<EnvRow[]>([]);
  const [saKey, setSaKey] = useState("");
  const [deploymentId, setDeploymentId] = useState<string | null>(null);
  const [deployedAction, setDeployedAction] = useState("full");

  useEffect(() => {
    if (!serverId && sshServers[0]) setServerId(String(sshServers[0].id));
  }, [serverId, sshServers]);

  const deployment = useQuery({
    queryKey: ["deployment", deploymentId],
    queryFn: () => remoteServersApi.deployment(deploymentId as string),
    enabled: !!deploymentId,
    refetchInterval: (q) => (q.state.data && !deploymentRunning(q.state.data) ? false : 1500),
  });

  const deploy = useMutation({
    mutationFn: () =>
      remoteServersApi.deployWorkflow(serverId, {
        workflow_name: workflowName,
        action,
        env: { ...(presetEnv ?? {}), ...rowsToRecord(rows) },
        sql,
        no_cache: noCache,
        service_account_key: saKey.trim() || undefined,
      }),
    onMutate: () => toast.info(`Deploying ${workflowName}…`),
    onSuccess: (d) => {
      setDeploymentId(String(d.id));
      setDeployedAction(action);
      // The values may be secrets: clear them once sent.
      setRows((r) => r.map((x) => ({ ...x, value: "" })));
      setSaKey("");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const server = sshServers.find((s) => String(s.id) === serverId);
  const d = deployment.data;
  const stages = stagesFor(deployedAction);

  if (servers.isSuccess && !sshServers.length)
    return (
      <p className="rounded-lg border border-dashed border-border p-4 text-sm text-muted-foreground">
        Add an SSH workflow server under Remote servers to deploy here. The flow runs docker compose
        over SSH, which HTTP deploy endpoints cannot.
      </p>
    );

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label>Server</Label>
          <Select value={serverId} onValueChange={setServerId}>
            <SelectTrigger>
              <SelectValue placeholder={servers.isLoading ? "Loading…" : "Choose a server"} />
            </SelectTrigger>
            <SelectContent>
              {sshServers.map((s) => (
                <SelectItem key={s.id} value={String(s.id)}>
                  {s.name}{" "}
                  <span className="text-muted-foreground">· {s.provider_label || s.provider}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label>Action</Label>
          <Select value={action} onValueChange={setAction}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ACTIONS.map((a) => (
                <SelectItem key={a.value} value={a.value}>
                  {a.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-[11px] text-muted-foreground">
            {ACTIONS.find((a) => a.value === action)?.detail}
          </p>
        </div>
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label>Extra .env values</Label>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setRows((r) => [...r, { key: "", value: "" }])}
          >
            <Plus /> Add
          </Button>
        </div>
        <p className="text-[11px] text-muted-foreground">
          On a server that already has this workflow, blanks keep the earlier .env answers.
        </p>
        {rows.map((r, i) => (
          <div key={i} className="flex gap-2">
            <Input
              value={r.key}
              placeholder="KEY"
              className="w-56 font-mono text-xs"
              onChange={(e) =>
                setRows((all) => all.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))
              }
            />
            <Input
              value={r.value}
              type="password"
              autoComplete="off"
              placeholder="value"
              onChange={(e) =>
                setRows((all) => all.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))
              }
            />
            <Button
              variant="ghost"
              size="icon"
              aria-label="Remove"
              onClick={() => setRows((all) => all.filter((_, j) => j !== i))}
            >
              <Trash2 />
            </Button>
          </div>
        ))}
        <div className="space-y-1.5">
          <Label htmlFor="sa-key">Service-account key for the server (optional)</Label>
          <Input
            id="sa-key"
            type="password"
            autoComplete="off"
            value={saKey}
            placeholder="Paste the key JSON — blank uses the workspace key"
            onChange={(e) => setSaKey(e.target.value)}
          />
        </div>
        <label className="flex items-center gap-2 text-xs">
          <Switch checked={noCache} onCheckedChange={setNoCache} /> Rebuild images without the cache
        </label>
      </div>

      <Button
        onClick={() => deploy.mutate()}
        disabled={!serverId || deploy.isPending || deploymentRunning(d)}
      >
        {deploy.isPending ? <Loader2 className="animate-spin" /> : <Rocket />} Deploy to{" "}
        {server?.name ?? "server"}
      </Button>

      {deploymentId && (
        <div className="grid gap-4 lg:grid-cols-[200px_1fr]">
          <StageList stages={stages} deployment={d} />
          <div className="space-y-2">
            {d?.error && <p className="text-sm text-red-400">{d.error}</p>}
            <pre className="custom-scrollbar max-h-72 overflow-auto rounded-md bg-muted/40 p-2 font-mono text-[11px] whitespace-pre-wrap">
              {d?.log || "Waiting for the first log lines…"}
            </pre>
          </div>
        </div>
      )}

      {d?.status === "succeeded" &&
        server &&
        (deployedAction === "full" || deployedAction === "bootstrap_compose") && (
          <div className="space-y-2 border-t border-border pt-4">
            <h4 className="text-sm font-semibold">Run on {server.name}</h4>
            <RunOnServerPanel server={server} workflowName={workflowName} />
          </div>
        )}
    </div>
  );
}
