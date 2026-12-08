/**
 * Everything to do with workflows on this server. SSH servers list what is deployed, and picking
 * one walks its lifecycle (package, build and start, run), landing on the next step: build until
 * something runs, then run. Other servers can only receive packages, so they get the deploy form.
 * The list refreshes once a deletion's command ends.
 */
import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Boxes, Hammer, Loader2, Package, Play, Trash2 } from "lucide-react";

import { errorMessage } from "@/api/client";
import type { RemoteServer, RemoteWorkflow } from "@/api/remoteServers";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import { BuildWorkflowPanel } from "../BuildWorkflowPanel";
import { DeleteRemoteWorkflowDialog } from "../DeleteRemoteWorkflowDialog";
import { DeployWorkflowPanel } from "../DeployWorkflowPanel";
import { CommandRunOutput, remoteWorkflowsKey, useRemoteWorkflows } from "../remoteShared";
import { RunOnServerPanel } from "../RunOnServerPanel";
import { timeAgo } from "../status";

type Step = "package" | "build" | "run";

function WorkflowLifecycle({
  server,
  workflow,
  canManage,
}: {
  server: RemoteServer;
  workflow: RemoteWorkflow;
  canManage: boolean;
}) {
  const qc = useQueryClient();
  const running = workflow.containers.some((c) => c.state === "running");
  const [step, setStep] = useState<Step>(running ? "run" : "build");
  const [deleting, setDeleting] = useState(false);
  const [deletion, setDeletion] = useState<number | null>(null);
  useEffect(() => setStep(running ? "run" : "build"), [workflow.name, running]);
  const refresh = () => void qc.invalidateQueries({ queryKey: remoteWorkflowsKey(server.id) });
  const STEPS: Array<[Step, string, typeof Package]> = [
    ["package", "Package", Package],
    ["build", "Build & start", Hammer],
    ["run", "Run", Play],
  ];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-1">
        {STEPS.map(([id, label, Icon]) => (
          <Button
            key={id}
            size="sm"
            variant={step === id ? "default" : "ghost"}
            onClick={() => setStep(id)}
          >
            <Icon /> {label}
          </Button>
        ))}
        {canManage && (
          <Button
            size="sm"
            variant="ghost"
            className="ml-auto text-red-400"
            onClick={() => setDeleting(true)}
          >
            <Trash2 /> Delete from server
          </Button>
        )}
      </div>
      {step === "package" && (
        <DeployWorkflowPanel server={server} workflowName={workflow.name} onDeployed={refresh} />
      )}
      {step === "build" && (
        <BuildWorkflowPanel server={server} workflow={workflow.name} onDone={refresh} />
      )}
      {step === "run" &&
        (running ? (
          <RunOnServerPanel server={server} workflowName={workflow.name} />
        ) : (
          <p className="text-sm text-muted-foreground">
            Nothing is running for this workflow yet: build and start it first.
          </p>
        ))}
      {deletion != null && <CommandRunOutput deploymentId={deletion} onDone={refresh} />}
      <DeleteRemoteWorkflowDialog
        open={deleting}
        onOpenChange={setDeleting}
        server={server}
        workflow={workflow.name}
        onStarted={setDeletion}
      />
    </div>
  );
}

function SshWorkflows({ server, canManage }: { server: RemoteServer; canManage: boolean }) {
  const q = useRemoteWorkflows(server.id);
  const rows = useMemo(() => q.data?.workflows ?? [], [q.data]);
  const [picked, setPicked] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  useEffect(() => {
    if (!picked && rows[0]) setPicked(rows[0].name);
  }, [rows, picked]);
  const current = rows.find((w) => w.name === picked) ?? null;
  return (
    <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
      <SectionCard
        icon={Boxes}
        title="On this server"
        actions={
          canManage ? (
            <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
              <Package /> Deploy
            </Button>
          ) : undefined
        }
      >
        {q.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : q.error ? (
          <p className="text-sm text-red-400">{errorMessage(q.error)}</p>
        ) : rows.length ? (
          <ul className="space-y-1">
            {rows.map((w) => {
              const up = w.containers.filter((c) => c.state === "running").length;
              return (
                <li key={w.name}>
                  <button
                    type="button"
                    className={cn(
                      "w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted/50",
                      w.name === picked && !adding && "bg-muted",
                    )}
                    onClick={() => {
                      setPicked(w.name);
                      setAdding(false);
                    }}
                  >
                    <span className="block truncate font-mono text-xs">{w.name}</span>
                    <span className="text-[11px] text-muted-foreground">
                      {up ? `${up} running` : "not running"} · {timeAgo(w.modified_at)}
                      {w.env ? "" : " · no .env"}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">Nothing deployed yet.</p>
        )}
      </SectionCard>
      <SectionCard title={adding || !current ? "Deploy a workflow" : current.name}>
        {adding || !current ? (
          canManage ? (
            <DeployWorkflowPanel
              server={server}
              onDeployed={(_, __, wf) => {
                setPicked(wf);
              }}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              You can view this server, but not deploy to it.
            </p>
          )
        ) : (
          <WorkflowLifecycle server={server} workflow={current} canManage={canManage} />
        )}
      </SectionCard>
    </div>
  );
}

export function WorkflowsTab({
  server,
  canManage = true,
}: {
  server: RemoteServer;
  canManage?: boolean | undefined;
}) {
  if (server.transport === "ssh") return <SshWorkflows server={server} canManage={canManage} />;
  return (
    <SectionCard
      icon={Package}
      title="Deploy a workflow"
      description="This server receives packages; it cannot list or run them."
    >
      <DeployWorkflowPanel server={server} />
    </SectionCard>
  );
}
