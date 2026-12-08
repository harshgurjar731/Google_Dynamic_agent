/**
 * The deployment dialog for a workflow: the package manifest (agents, activities and agent tools
 * bundled into the worker, connectors), the setup form, the package download, deploy-and-run to a
 * server, and the past deployments. A packaging problem (an unapproved tool, the tool service
 * down) is an answer, not a blip, so it is shown and not retried.
 */
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bot, Download, Loader2, Package, Plug, Wrench } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { remoteServersApi } from "@/api/remoteServers";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

import { DeployAndRunPanel } from "./DeployAndRunPanel";
import { DeploySetupForm } from "./deploySetup";
import {
  emptySetup,
  setupProblems,
  setupRequest,
  type DeploymentManifest,
  type SetupState,
} from "./deploySetupModel";

function ManifestSummary({ manifest }: { manifest: DeploymentManifest }) {
  const activities = manifest.dynamic_tools.filter((t) => t.purpose === "activity");
  const agentTools = manifest.dynamic_tools.filter((t) => t.purpose !== "activity");
  const groups: Array<{ icon: typeof Bot; title: string; items: string[] }> = [
    {
      icon: Bot,
      title: "Agents",
      items: manifest.agents.map((a) => (a.model ? `${a.name} · ${a.model}` : a.name)),
    },
    {
      icon: Wrench,
      title: "Activities",
      items: activities.map((t) => (t.version ? `${t.name} v${t.version}` : t.name)),
    },
    {
      icon: Package,
      title: "Agent tools",
      items: [...agentTools.map((t) => t.name), ...manifest.native_tools],
    },
    { icon: Plug, title: "Connectors", items: manifest.connectors.map((c) => c.connector_name) },
  ];
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {groups.map((g) => (
        <div key={g.title} className="rounded-lg border border-border p-3">
          <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold">
            <g.icon className="h-3.5 w-3.5" /> {g.title}
            <span className="font-normal text-muted-foreground">({g.items.length})</span>
          </p>
          {g.items.length ? (
            <ul className="space-y-0.5 text-xs text-muted-foreground">
              {g.items.map((x) => (
                <li key={x} className="truncate font-mono">
                  {x}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-muted-foreground">None</p>
          )}
        </div>
      ))}
      {(manifest.uses_knowledge_graph || manifest.uses_sql_tools) && (
        <p className="text-xs text-muted-foreground sm:col-span-2">
          {manifest.uses_knowledge_graph && "Includes Neo4j for the knowledge graph. "}
          {manifest.uses_sql_tools && "Uses SQL tools."}
        </p>
      )}
    </div>
  );
}

function Deployments({ workflowName }: { workflowName: string }) {
  const q = useQuery({
    queryKey: ["workflow-deployments", workflowName],
    queryFn: () => remoteServersApi.workflowDeployments(workflowName),
  });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (q.isError) return <p className="text-sm text-red-400">{errorMessage(q.error)}</p>;
  if (!q.data?.length)
    return <p className="text-sm text-muted-foreground">Not deployed to any server yet.</p>;
  return (
    <ul className="divide-y divide-border rounded-lg border border-border">
      {q.data.map((d) => (
        <li
          key={d.id}
          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
        >
          <span>
            <span className="font-medium">{d.server_name || d.server_id}</span>{" "}
            <span className="text-xs text-muted-foreground">
              · {String(d.options["action"] ?? d.kind)}
            </span>
          </span>
          <span className="flex items-center gap-2 text-xs">
            <span
              className={cn(
                "rounded-full px-2 py-px",
                d.status === "succeeded" && "bg-emerald-500/15 text-emerald-300",
                d.status === "failed" && "bg-red-500/15 text-red-300",
                (d.status === "running" || d.status === "queued") && "bg-primary/15 text-primary",
              )}
            >
              {d.status}
            </span>
            <CreatedAt value={d.created_at} />
          </span>
          {d.error && <p className="w-full text-xs text-red-400">{d.error}</p>}
        </li>
      ))}
    </ul>
  );
}

export function DeployPackageModal({
  workflowName,
  open,
  onOpenChange,
}: {
  workflowName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const manifest = useQuery({
    queryKey: ["deployment-manifest", workflowName],
    queryFn: () => workflowsApi.getDeploymentManifest(workflowName),
    enabled: open,
    retry: false,
  });
  const [setup, setSetup] = useState<SetupState>(() => emptySetup(null));
  const [downloading, setDownloading] = useState(false);
  useEffect(() => {
    if (manifest.data) setSetup(emptySetup(manifest.data));
  }, [manifest.data]);

  const problems = manifest.data ? setupProblems(manifest.data, setup) : [];

  const download = async () => {
    if (!manifest.data) return;
    setDownloading(true);
    try {
      const { blob, filename } = await workflowsApi.buildDeploymentPackage(
        workflowName,
        setupRequest(manifest.data, setup),
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
      toast.success(`Downloaded ${filename}`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setDownloading(false);
    }
  };

  const request = manifest.data ? setupRequest(manifest.data, setup) : null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[90vh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Deploy {workflowName}</DialogTitle>
          <DialogDescription>
            A self-contained worker package: the workflow, its agents and activities, and a docker
            compose file.
          </DialogDescription>
        </DialogHeader>
        {manifest.isLoading ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Reading the workflow…
          </p>
        ) : manifest.isError ? (
          <p className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-sm text-red-300">
            {errorMessage(manifest.error)}
          </p>
        ) : manifest.data ? (
          <Tabs defaultValue="package">
            <TabsList>
              <TabsTrigger value="package">Package</TabsTrigger>
              <TabsTrigger value="setup">Setup</TabsTrigger>
              <TabsTrigger value="server">Deploy &amp; run</TabsTrigger>
              <TabsTrigger value="history">Deployments</TabsTrigger>
            </TabsList>
            <TabsContent value="package" className="space-y-4 pt-3">
              <ManifestSummary manifest={manifest.data} />
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  onClick={() => void download()}
                  disabled={downloading || problems.length > 0}
                >
                  {downloading ? <Loader2 className="animate-spin" /> : <Download />} Download
                  package
                </Button>
                {problems.length > 0 && (
                  <span className="text-xs text-amber-300">
                    Finish the setup first: {problems.join("; ")}
                  </span>
                )}
              </div>
            </TabsContent>
            <TabsContent value="setup" className="pt-3">
              <DeploySetupForm manifest={manifest.data} state={setup} onChange={setSetup} />
            </TabsContent>
            <TabsContent value="server" className="pt-3">
              <DeployAndRunPanel
                workflowName={workflowName}
                env={request?.env}
                sql={request?.sql ?? undefined}
              />
            </TabsContent>
            <TabsContent value="history" className="pt-3">
              <Deployments workflowName={workflowName} />
            </TabsContent>
          </Tabs>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
