/**
 * The server console: run a preset or custom command on an SSH server, in the deploy directory or
 * a workflow's directory, with a streamed log and cancel. This runs arbitrary shell commands on the
 * server, so the page gates it by `remote_servers.manage`.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Play } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";

import { CommandRunOutput, useRemoteWorkflows } from "./remoteShared";

/** Radix Select items cannot have an empty value. */
const DEPLOY_DIR = "__deploy_dir__";
const CUSTOM = "__custom__";

export function RemoteConsole({ server }: { server: RemoteServer }) {
  const catalog = useQuery({
    queryKey: ["remote-servers", "providers"],
    queryFn: remoteServersApi.providers,
    staleTime: 300_000,
  });
  const workflows = useRemoteWorkflows(server.id);
  const [where, setWhere] = useState(DEPLOY_DIR);
  const [preset, setPreset] = useState(CUSTOM);
  const [command, setCommand] = useState("");
  const [busy, setBusy] = useState(false);
  const [deploymentId, setDeploymentId] = useState<number | null>(null);

  const scope = where === DEPLOY_DIR ? "server" : "workflow";
  const presets = (catalog.data?.command_presets ?? []).filter((p) => p.scope === scope);
  const chosen = presets.find((p) => p.id === preset);

  const run = async () => {
    setBusy(true);
    try {
      const d = await remoteServersApi.runCommand(server.id, {
        ...(chosen ? { preset: chosen.id } : { command }),
        workflow: where === DEPLOY_DIR ? null : where,
      });
      setDeploymentId(d.id);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label>Run in</Label>
          <Select
            value={where}
            onValueChange={(v) => {
              setWhere(v);
              setPreset(CUSTOM);
            }}
          >
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={DEPLOY_DIR}>The deploy directory</SelectItem>
              {(workflows.data?.workflows ?? []).map((w) => (
                <SelectItem key={w.name} value={w.name}>
                  {w.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <Label>Command</Label>
          <Select value={preset} onValueChange={setPreset}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={CUSTOM}>Custom command</SelectItem>
              {presets.map((p) => (
                <SelectItem key={p.id} value={p.id}>
                  {p.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      {chosen ? (
        <pre className="overflow-x-auto rounded-md border border-border bg-muted/30 p-2 font-mono text-[11px] whitespace-pre-wrap">
          {chosen.command}
        </pre>
      ) : (
        <Textarea
          rows={3}
          className="font-mono text-xs"
          placeholder="docker ps"
          value={command}
          onChange={(e) => setCommand(e.target.value)}
        />
      )}
      {chosen?.long_running && (
        <p className="text-xs text-amber-300">This keeps running until you cancel it.</p>
      )}
      <Button disabled={busy || (!chosen && !command.trim())} onClick={() => void run()}>
        {busy ? <Loader2 className="animate-spin" /> : <Play />} Run
      </Button>
      {deploymentId != null && <CommandRunOutput key={deploymentId} deploymentId={deploymentId} />}
    </div>
  );
}
