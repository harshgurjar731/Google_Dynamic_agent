/**
 * Sends a workflow package to a workflow-deployment server. Either the workflow is fixed and the
 * user picks a server, or the server is fixed and the user picks a workflow.
 */
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Send } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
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
import { Textarea } from "@/components/ui/textarea";

import { DeploymentLog } from "./Deployments";
import { KeyValueRows, rowsToRecord, type KeyValueRow } from "./remoteShared";

export function DeployWorkflowPanel({
  server: fixedServer,
  workflowName: fixedWorkflow,
  onDeployed,
}: {
  server?: RemoteServer | undefined;
  workflowName?: string | undefined;
  onDeployed?: ((deploymentId: number, serverId: number, workflow: string) => void) | undefined;
}) {
  const catalog = useQuery({
    queryKey: ["remote-servers", "providers"],
    queryFn: remoteServersApi.providers,
    staleTime: 300_000,
  });
  const servers = useQuery({
    queryKey: ["remote-servers", "list", "workflow"],
    queryFn: () => remoteServersApi.list("workflow"),
    enabled: !fixedServer,
  });
  const workflows = useQuery({
    queryKey: ["workflows"],
    queryFn: () => workflowsApi.list(),
    enabled: !fixedWorkflow,
  });

  const [serverId, setServerId] = useState<string>(fixedServer ? String(fixedServer.id) : "");
  const [workflow, setWorkflow] = useState(fixedWorkflow ?? "");
  const [action, setAction] = useState("full");
  const [customCommand, setCustomCommand] = useState("");
  const [credential, setCredential] = useState("");
  const [env, setEnv] = useState<KeyValueRow[]>([]);
  const [noCache, setNoCache] = useState(false);
  const [busy, setBusy] = useState(false);
  const [deploymentId, setDeploymentId] = useState<number | null>(null);

  useEffect(() => {
    if (!serverId && servers.data?.[0]) setServerId(String(servers.data[0].id));
  }, [servers.data, serverId]);

  const server = fixedServer ?? servers.data?.find((s) => String(s.id) === serverId);
  const isSsh = server?.transport === "ssh";

  const deploy = async () => {
    if (!server || !workflow) return;
    setBusy(true);
    try {
      const d = await remoteServersApi.deployWorkflow(server.id, {
        workflow_name: workflow,
        action: isSsh ? action : undefined,
        ...(action === "custom" && customCommand.trim() ? { custom_command: customCommand } : {}),
        ...(credential.trim() ? { service_account_key: credential.trim() } : {}),
        env: rowsToRecord(env),
        no_cache: noCache,
      });
      toast.success(`Deploying ${workflow} to ${server.name}…`);
      setDeploymentId(d.id);
      setCredential("");
      setEnv([]);
      onDeployed?.(d.id, server.id, workflow);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        {!fixedServer && (
          <div className="space-y-1">
            <Label>Server</Label>
            <Select value={serverId} onValueChange={setServerId}>
              <SelectTrigger>
                <SelectValue
                  placeholder={servers.data?.length ? "Choose a server" : "No workflow servers yet"}
                />
              </SelectTrigger>
              <SelectContent>
                {(servers.data ?? []).map((s) => (
                  <SelectItem key={s.id} value={String(s.id)}>
                    {s.name} <span className="text-muted-foreground">· {s.provider_label}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
        {!fixedWorkflow && (
          <div className="space-y-1">
            <Label>Workflow</Label>
            <Select value={workflow} onValueChange={setWorkflow}>
              <SelectTrigger>
                <SelectValue placeholder="Choose a workflow" />
              </SelectTrigger>
              <SelectContent>
                {(workflows.data ?? []).map((w) => (
                  <SelectItem key={w.name} value={w.name}>
                    {w.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
        {isSsh && (
          <div className="space-y-1 sm:col-span-2">
            <Label>After uploading</Label>
            <Select value={action} onValueChange={setAction}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(catalog.data?.workflow_actions ?? []).map((a) => (
                  <SelectItem key={a.id} value={a.id}>
                    {a.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
      </div>
      {isSsh && action === "custom" && (
        <div className="space-y-1">
          <Label>Custom command</Label>
          <Textarea
            rows={3}
            className="font-mono text-xs"
            value={customCommand}
            onChange={(e) => setCustomCommand(e.target.value)}
            placeholder={String(
              server?.config["post_deploy_command"] ?? "Runs in the workflow's folder",
            )}
          />
        </div>
      )}
      <div className="space-y-1">
        <Label>Target service-account key JSON (optional)</Label>
        <Input
          type="password"
          value={credential}
          onChange={(e) => setCredential(e.target.value)}
          placeholder="Leave blank to use the platform's credentials"
          autoComplete="off"
        />
      </div>
      <div className="space-y-1">
        <Label>Environment answers</Label>
        <KeyValueRows rows={env} onChange={setEnv} secret />
      </div>
      {isSsh && (
        <label className="flex items-center gap-2 text-sm">
          <Switch checked={noCache} onCheckedChange={setNoCache} /> Build without cache
        </label>
      )}
      <Button disabled={!server || !workflow || busy} onClick={() => void deploy()}>
        {busy ? <Loader2 className="animate-spin" /> : <Send />} Deploy
      </Button>
      {deploymentId != null && <DeploymentLog id={deploymentId} />}
    </div>
  );
}
