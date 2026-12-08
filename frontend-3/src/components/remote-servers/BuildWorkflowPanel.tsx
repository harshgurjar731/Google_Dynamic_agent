/**
 * Builds and starts a deployed workflow's worker on an SSH server (docker compose build/up), with
 * optional no-cache, pull, bootstrap and build arguments. A package runs one service: tool and
 * activity code is bundled into the worker, so the only service is `backend`. Values may be
 * secrets, so they are cleared from the form after sending.
 */
import { useState } from "react";
import { Hammer, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { PROVIDER } from "@/lib/provider";

import { CommandRunOutput, KeyValueRows, rowsToRecord, type KeyValueRow } from "./remoteShared";

const BUILD_SERVICES = ["backend"] as const;

const FLAGS = [
  ["start", "Start after building", "Runs the worker (docker compose up -d)."],
  ["no_cache", "No cache", "Rebuild every layer."],
  ["pull", "Pull base images", "Fetch newer base images first."],
  [
    "run_bootstrap",
    "Run bootstrap",
    "Create the package's agents, connectors and knowledge first.",
  ],
  ["force_recreate", "Force recreate", "Recreate containers even if unchanged."],
  ["remove_orphans", "Remove orphans", "Remove containers no longer in the compose file."],
] as const;

type Flag = (typeof FLAGS)[number][0];

export function BuildWorkflowPanel({
  server,
  workflow,
  onDone,
}: {
  server: RemoteServer;
  workflow: string;
  onDone?: (() => void) | undefined;
}) {
  const [flags, setFlags] = useState<Record<Flag, boolean>>({
    start: true,
    no_cache: false,
    pull: false,
    run_bootstrap: false,
    force_recreate: false,
    remove_orphans: false,
  });
  const [buildArgs, setBuildArgs] = useState<KeyValueRow[]>([]);
  const [env, setEnv] = useState<KeyValueRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [deploymentId, setDeploymentId] = useState<number | null>(null);

  const build = async () => {
    setBusy(true);
    try {
      const d = await remoteServersApi.build(server.id, {
        workflow,
        services: [...BUILD_SERVICES],
        ...flags,
        build_args: rowsToRecord(buildArgs),
        env: rowsToRecord(env),
      });
      toast.success(`Building ${workflow} on ${server.name}…`);
      setDeploymentId(d.id);
      // Values may be secrets: never keep them in the form.
      setBuildArgs([]);
      setEnv([]);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Builds the package’s image and starts the {PROVIDER.workflows} worker with docker compose.
        The worker polls the platform’s {PROVIDER.workflows} for this workflow’s runs.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {FLAGS.map(([key, label, help]) => (
          <label
            key={key}
            className="flex items-start gap-2 rounded-md border border-border p-2 text-sm"
          >
            <Switch
              checked={flags[key]}
              onCheckedChange={(c) => setFlags((f) => ({ ...f, [key]: c }))}
            />
            <span>
              <span className="font-medium">{label}</span>
              <span className="block text-xs text-muted-foreground">{help}</span>
            </span>
          </label>
        ))}
      </div>
      <div className="space-y-1">
        <Label>Build arguments</Label>
        <KeyValueRows rows={buildArgs} onChange={setBuildArgs} />
      </div>
      <div className="space-y-1">
        <Label>Environment for this build</Label>
        <p className="text-xs text-muted-foreground">
          Merged into the package’s .env, e.g. GOOGLE_SA_JSON_B64 or TEMPORAL_ADDRESS. Cleared from
          this form once sent.
        </p>
        <KeyValueRows rows={env} onChange={setEnv} secret />
      </div>
      <Button disabled={busy || !workflow} onClick={() => void build()}>
        {busy ? <Loader2 className="animate-spin" /> : <Hammer />}{" "}
        {flags.start ? "Build & start" : "Build"}
      </Button>
      {deploymentId != null && <CommandRunOutput deploymentId={deploymentId} onDone={onDone} />}
    </div>
  );
}
