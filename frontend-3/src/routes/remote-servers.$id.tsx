/**
 * `/remote-servers/$id`: one remote server, with tabs (`?tab=`) for overview, workflows or tools,
 * console, deployments and settings, plus diagnostics, removal and Brev provisioning. A tab this
 * server does not have falls back to the overview. Provisioning rewrites the host, key and
 * diagnostics, so the server reloads once it ends, and the provider account is refreshed (a run
 * may have logged the CLI out, or back in).
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, Server } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { deploymentRunning, remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import {
  DeploymentHistory,
  DeploymentLog,
  useDeployment,
} from "@/components/remote-servers/Deployments";
import { OverviewTab } from "@/components/remote-servers/detail/OverviewTab";
import { ServerHeader } from "@/components/remote-servers/detail/ServerHeader";
import { PushToolPanel } from "@/components/remote-servers/detail/ServerPanels";
import { SettingsTab } from "@/components/remote-servers/detail/SettingsTab";
import {
  isServerTab,
  SERVER_TABS,
  tabsFor,
  type ServerTab,
} from "@/components/remote-servers/detail/tabs";
import { WorkflowsTab } from "@/components/remote-servers/detail/WorkflowsTab";
import { ACCOUNTS_KEY, useProviderCatalog } from "@/components/remote-servers/ProviderAccounts";
import { RemoteConsole } from "@/components/remote-servers/RemoteConsole";
import { ServerForm } from "@/components/remote-servers/ServerForm";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAllowed } from "@/lib/policy";

export const Route = createFileRoute("/remote-servers/$id")({
  head: () => ({ meta: [{ title: "Remote Server — Agentic AI Design Patterns" }] }),
  validateSearch: (s: Record<string, unknown>): { tab?: ServerTab | undefined } => ({
    tab: isServerTab(s["tab"]) ? s["tab"] : undefined,
  }),
  component: RemoteServerDetailPage,
});

function BackLink() {
  return (
    <Link
      to="/remote-servers"
      className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
    >
      <ChevronLeft className="h-3.5 w-3.5" /> Remote Servers
    </Link>
  );
}

function DeploymentsTab({ server }: { server: RemoteServer }) {
  const q = useQuery({
    queryKey: QK.remoteServerDeployments(String(server.id)),
    queryFn: () => remoteServersApi.deployments(server.id),
    refetchInterval: 5000,
  });
  const [open, setOpen] = useState<number | null>(null);
  const list = q.data ?? [];
  const current = open ?? list[0]?.id ?? null;
  if (q.isLoading) return <Skeleton className="h-48" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!list.length)
    return <p className="text-sm text-muted-foreground">Nothing deployed to this server yet.</p>;
  return (
    <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
      <DeploymentHistory deployments={list} onOpen={(d) => setOpen(d.id)} selected={current} />
      {current !== null && <DeploymentLog key={current} id={current} />}
    </div>
  );
}

/** Watches a provisioning run; when it ends, the server (new host, key, diagnostics) and the account are reloaded. */
function ProvisionWatch({
  id,
  serverId,
  onEnded,
}: {
  id: number;
  serverId: string;
  onEnded: () => void;
}) {
  const qc = useQueryClient();
  const d = useDeployment(id);
  const running = !d.data || deploymentRunning(d.data);
  useEffect(() => {
    if (running) return;
    void qc.invalidateQueries({ queryKey: QK.remoteServer(serverId) });
    void qc.invalidateQueries({ queryKey: ACCOUNTS_KEY });
    void qc.invalidateQueries({ queryKey: QK.remoteServerAccounts() });
    onEnded();
  }, [running, qc, serverId, onEnded]);
  return <DeploymentLog id={id} title="Provisioning" />;
}

function RemoteServerDetailPage() {
  const { id } = Route.useParams();
  const { tab } = Route.useSearch();
  const navigate = useNavigate({ from: "/remote-servers/$id" });
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/remote-servers");
  const q = useQuery({ queryKey: QK.remoteServer(id), queryFn: () => remoteServersApi.get(id) });
  const catalog = useProviderCatalog();
  const [editing, setEditing] = useState(false);
  const [provisionId, setProvisionId] = useState<number | null>(null);
  usePageCrumbs(
    q.data ? [{ label: "Remote Servers", to: "/remote-servers" }, { label: q.data.name }] : null,
  );

  // Workflows, push, console and settings all change the server: refresh everything under it.
  const refresh = () => qc.invalidateQueries({ queryKey: QK.remoteServer(id) });
  const check = useMutation({
    mutationFn: () => remoteServersApi.check(id),
    onSuccess: async (r) => {
      if (r.ok) toast.success("All checks passed.");
      else toast.error(`Server is ${r.status}.`);
      await Promise.all([refresh(), qc.invalidateQueries({ queryKey: QK.remoteServers() })]);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => remoteServersApi.remove(id),
    onSuccess: async () => {
      toast.success("Server removed.");
      await qc.invalidateQueries({ queryKey: QK.remoteServers() });
      void navigate({ to: "/remote-servers" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const provision = useMutation({
    mutationFn: () => remoteServersApi.provision(id),
    onSuccess: (d) => {
      setProvisionId(d.id);
      void navigate({ search: { tab: "settings" }, replace: true });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.error && !q.data) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data)
    return (
      <EmptyState
        icon={<Server />}
        title="Server not found"
        action={
          <Button asChild variant="outline">
            <Link to="/remote-servers">Back to remote servers</Link>
          </Button>
        }
      />
    );
  const server = q.data;
  const tabs = tabsFor(server);
  const active: ServerTab = tab && tabs.includes(tab) ? tab : "overview";
  const provider = catalog.data?.providers.find((p) => p.id === server.provider);
  const onRemove = () => {
    if (
      window.confirm(
        `Remove ${server.name}? Its deployment history goes too; nothing on the host is touched.`,
      )
    )
      remove.mutate();
  };

  return (
    <div className="space-y-5">
      <BackLink />
      <ServerHeader
        server={server}
        onCheck={() => check.mutate()}
        checking={check.isPending}
        onEdit={() => setEditing(true)}
        onRemove={onRemove}
        {...(provider?.provisioned
          ? {
              onProvision: () => provision.mutate(),
              provisioning: provision.isPending || provisionId !== null,
            }
          : {})}
        canManage={canManage}
      />
      <Tabs
        value={active}
        onValueChange={(v) =>
          void navigate({
            search: { tab: v === "overview" ? undefined : (v as ServerTab) },
            replace: true,
          })
        }
      >
        <TabsList>
          {tabs.map((t) => (
            <TabsTrigger key={t} value={t}>
              {SERVER_TABS[t]}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="overview" className="mt-4">
          <OverviewTab
            server={server}
            onTab={(t) => void navigate({ search: { tab: t }, replace: true })}
          />
        </TabsContent>
        <TabsContent value="workflows" className="mt-4">
          <WorkflowsTab server={server} canManage={canManage} />
        </TabsContent>
        <TabsContent value="tools" className="mt-4">
          <PushToolPanel server={server} />
        </TabsContent>
        <TabsContent value="console" className="mt-4">
          <RemoteConsole server={server} />
        </TabsContent>
        <TabsContent value="deployments" className="mt-4">
          <DeploymentsTab server={server} />
        </TabsContent>
        <TabsContent value="settings" className="mt-4 space-y-4">
          {provisionId !== null && (
            <ProvisionWatch id={provisionId} serverId={id} onEnded={() => setProvisionId(null)} />
          )}
          <SettingsTab
            server={server}
            onCheck={() => check.mutate()}
            checking={check.isPending}
            onEdit={() => setEditing(true)}
            onRemove={onRemove}
            canManage={canManage}
          />
        </TabsContent>
      </Tabs>
      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Edit {server.name}</DialogTitle>
          </DialogHeader>
          <ServerForm
            server={server}
            onSaved={async () => {
              setEditing(false);
              await Promise.all([
                refresh(),
                qc.invalidateQueries({ queryKey: QK.remoteServers() }),
              ]);
            }}
            onCancel={() => setEditing(false)}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}
