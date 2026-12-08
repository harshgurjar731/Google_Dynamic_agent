/**
 * The server overview: a "Get this server ready" checklist, ticked from data the page already has,
 * plus the next actions.
 */
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Circle, ClipboardCheck } from "lucide-react";

import { remoteServersApi, type Deployment, type RemoteServer } from "@/api/remoteServers";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";

import { CheckReportView } from "../CheckReportView";
import { DeploymentHistory } from "../Deployments";
import { useRemoteWorkflows } from "../remoteShared";
import { containersUp, type ServerTab } from "./tabs";

interface SetupStep {
  label: string;
  done: boolean;
  hint: string;
  tab?: ServerTab | undefined;
}

const ok = (d: Deployment) => d.status === "succeeded";

export function setupSteps(
  server: RemoteServer,
  deployments: Deployment[],
  remote: { supported: boolean; workflows: Parameters<typeof containersUp>[0] } | undefined,
): SetupStep[] {
  const connected = server.last_status === "healthy" || server.last_status === "degraded";
  if (server.purpose === "tool")
    return [
      {
        label: "Connected",
        done: connected,
        hint: "Run a check to confirm the endpoint answers.",
        tab: "settings",
      },
      {
        label: "Tool pushed",
        done: deployments.some((d) => d.kind === "tool" && ok(d)),
        hint: "Send a tool's code to the server.",
        tab: "tools",
      },
    ];
  const sent = deployments.some((d) => d.kind === "workflow" && ok(d));
  if (!remote?.supported)
    return [
      {
        label: "Connected",
        done: connected,
        hint: "Run a check to confirm the endpoint answers.",
        tab: "settings",
      },
      { label: "Package sent", done: sent, hint: "Deploy a workflow package.", tab: "workflows" },
    ];
  return [
    {
      label: "Connected",
      done: connected,
      hint: "Run a check: SSH, Docker and disk space.",
      tab: "settings",
    },
    { label: "Package sent", done: sent, hint: "Deploy a workflow package.", tab: "workflows" },
    {
      label: "Workflow deployed",
      done: (remote.workflows ?? []).length > 0,
      hint: "The package is unpacked in the deploy path.",
      tab: "workflows",
    },
    {
      label: "Built & started",
      done:
        deployments.some((d) => d.kind === "command" && d.options["action"] === "build" && ok(d)) ||
        containersUp(remote.workflows) > 0,
      hint: "Build the worker image and start it.",
      tab: "workflows",
    },
    {
      label: "Worker running",
      done: containersUp(remote.workflows) > 0,
      hint: "The worker container is up and polling.",
      tab: "workflows",
    },
  ];
}

export function OverviewTab({
  server,
  onTab,
}: {
  server: RemoteServer;
  onTab?: ((t: ServerTab) => void) | undefined;
}) {
  const deployments = useQuery({
    queryKey: ["remote-servers", String(server.id), "deployments"],
    queryFn: () => remoteServersApi.deployments(server.id),
  });
  const remote = useRemoteWorkflows(
    server.id,
    server.purpose === "workflow" && server.transport === "ssh",
  );
  const steps = setupSteps(server, deployments.data ?? [], remote.data);
  const next = steps.find((s) => !s.done);
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <SectionCard
        icon={ClipboardCheck}
        title="Get this server ready"
        description={next ? `Next: ${next.label.toLowerCase()}` : "Ready."}
      >
        <ol className="space-y-2">
          {steps.map((s) => (
            <li key={s.label} className="flex items-start gap-2 text-sm">
              {s.done ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 text-emerald-400" />
              ) : (
                <Circle className="mt-0.5 h-4 w-4 text-muted-foreground" />
              )}
              <span className="flex-1">
                <span className={s.done ? "" : "font-medium"}>{s.label}</span>
                {!s.done && <span className="block text-xs text-muted-foreground">{s.hint}</span>}
              </span>
              {!s.done && s === next && s.tab && onTab && (
                <Button size="sm" variant="outline" className="h-7" onClick={() => onTab(s.tab!)}>
                  Go
                </Button>
              )}
            </li>
          ))}
        </ol>
      </SectionCard>
      <SectionCard title="Last check">
        <CheckReportView report={server.last_check} />
      </SectionCard>
      <SectionCard title="Recent deployments" className="lg:col-span-2">
        <DeploymentHistory
          deployments={(deployments.data ?? []).slice(0, 5)}
          onOpen={() => onTab?.("deployments")}
        />
      </SectionCard>
    </div>
  );
}
