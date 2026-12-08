/**
 * `/remote-servers`: every remote server, grouped by purpose when there is no filter or search,
 * with a health summary, check-all, provider accounts, bulk delete and a get-started guide. One
 * selection spans every visible section.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  HeartPulse,
  Loader2,
  Plus,
  Rocket,
  Search,
  Server,
  ServerCog,
  Workflow,
} from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { remoteServersApi, type RemoteServer, type ServerPurpose } from "@/api/remoteServers";
import { ProviderAccountsPanel } from "@/components/remote-servers/ProviderAccounts";
import { AddServerCard, ServerCard } from "@/components/remote-servers/ServerCard";
import {
  PURPOSE_LABEL,
  serverState,
  STATE_TONE,
  type ServerState,
} from "@/components/remote-servers/status";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useBulkDelete, useBulkSelection, type BulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/remote-servers/")({
  head: () => ({ meta: [{ title: "Remote Servers — Agentic AI Design Patterns" }] }),
  component: RemoteServersPage,
});

type Filter = "all" | ServerPurpose;
const STATES: ServerState[] = ["healthy", "degraded", "unreachable", "unknown"];
const STATE_LABEL: Record<ServerState, string> = {
  healthy: "Healthy",
  degraded: "Degraded",
  unreachable: "Unreachable",
  unknown: "Not checked",
};
const getId = (s: RemoteServer) => String(s.id);
const getLabel = (s: RemoteServer) => s.name;
const always = () => true;

function healthOf(servers: RemoteServer[]): Record<ServerState, number> {
  const out: Record<ServerState, number> = { healthy: 0, degraded: 0, unreachable: 0, unknown: 0 };
  for (const s of servers) out[serverState(s)] += 1;
  return out;
}

function HealthSummary({ servers }: { servers: RemoteServer[] }) {
  const h = healthOf(servers);
  return (
    <div className="flex flex-wrap gap-2">
      {STATES.filter((s) => h[s] > 0).map((s) => (
        <span key={s} className={cn("rounded-full border px-2.5 py-0.5 text-xs", STATE_TONE[s])}>
          {h[s]} {STATE_LABEL[s].toLowerCase()}
        </span>
      ))}
    </div>
  );
}

function CardGrid({
  servers,
  selection,
  canManage,
  withAdd,
}: {
  servers: RemoteServer[];
  selection: BulkSelection<RemoteServer>;
  canManage: boolean;
  withAdd: boolean;
}) {
  return (
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
      {servers.map((s) => (
        <SelectableItem key={s.id} selection={selection} id={getId(s)} item={s}>
          <ServerCard server={s} canManage={canManage} />
        </SelectableItem>
      ))}
      {withAdd && canManage && <AddServerCard />}
    </div>
  );
}

function GetStarted() {
  const steps = [
    {
      icon: Workflow,
      title: "Workflow deployment",
      text: "A host that runs exported workflows: unpack, build and start their containers.",
    },
    {
      icon: ServerCog,
      title: "Tool deployment",
      text: "An HTTP tool server that receives tools built here and serves them.",
    },
    {
      icon: Rocket,
      title: "Deploy",
      text: "From a workflow or tool page, send it to a server and follow the log.",
    },
  ];
  return (
    <div className="rounded-xl border border-border bg-card/60 p-4">
      <p className="mb-3 text-sm font-medium">Get started</p>
      <ul className="grid gap-3 md:grid-cols-3">
        {steps.map((s) => (
          <li key={s.title} className="flex gap-2.5">
            <s.icon className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
            <div>
              <p className="text-sm font-medium">{s.title}</p>
              <p className="text-xs text-muted-foreground">{s.text}</p>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function RemoteServersPage() {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/remote-servers");
  const q = useQuery({ queryKey: QK.remoteServers(), queryFn: () => remoteServersApi.list() });
  const [filter, setFilter] = useState<Filter>("all");
  const [text, setText] = useState("");
  const all = useMemo(() => q.data ?? [], [q.data]);
  const visible = useMemo(() => {
    const t = text.trim().toLowerCase();
    return all
      .filter((s) => filter === "all" || s.purpose === filter)
      .filter(
        (s) =>
          !t ||
          s.name.toLowerCase().includes(t) ||
          s.url.toLowerCase().includes(t) ||
          s.provider_label.toLowerCase().includes(t),
      )
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [all, filter, text]);
  const selection = useBulkSelection(visible, getId, always, getLabel, canManage);
  const bulk = useBulkDelete({
    noun: "server",
    deleteOne: (id: string) => remoteServersApi.remove(id),
    invalidate: [QK.remoteServers()],
    selection,
  });
  const checkAll = useMutation({
    mutationFn: () => remoteServersApi.checkAll(),
    onSuccess: async (r) => {
      const n = (s: string) => r.results.filter((x) => x.status === s).length;
      toast.success(
        `Checked: ${n("healthy")} healthy, ${n("degraded")} degraded, ${n("unreachable")} unreachable.`,
      );
      await qc.invalidateQueries({ queryKey: QK.remoteServers() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const grouped = filter === "all" && !text.trim();

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Integrations"
        title="Remote Servers"
        description="Hosts that run exported workflows, and servers that serve the tools built here."
        actions={
          <div className="flex gap-2">
            <Button
              variant="outline"
              disabled={checkAll.isPending || !all.length}
              onClick={() => checkAll.mutate()}
            >
              {checkAll.isPending ? <Loader2 className="animate-spin" /> : <HeartPulse />} Check all
            </Button>
            {canManage && (
              <Button asChild>
                <Link to="/remote-servers/new">
                  <Plus /> Add server
                </Link>
              </Button>
            )}
          </div>
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : all.length === 0 ? (
        <div className="space-y-4">
          <EmptyState
            icon={<Server />}
            title="No remote servers yet"
            description="Add a host to deploy workflows to, or a tool server to publish tools on."
            action={
              canManage && (
                <Button asChild>
                  <Link to="/remote-servers/new">
                    <Plus /> Add server
                  </Link>
                </Button>
              )
            }
          />
          <GetStarted />
          {canManage && <ProviderAccountsPanel />}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-lg border border-border p-0.5">
              {(["all", "workflow", "tool"] as Filter[]).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setFilter(f)}
                  className={cn(
                    "rounded-md px-2.5 py-1 text-xs",
                    filter === f
                      ? "bg-muted text-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {f === "all" ? "All" : PURPOSE_LABEL[f]}
                </button>
              ))}
            </div>
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Search servers"
                className="h-8 w-56 pl-8"
              />
            </div>
            <HealthSummary servers={all} />
          </div>
          <BulkActionBar
            selection={selection}
            noun="server"
            onDelete={bulk.run}
            deleting={bulk.running}
          />
          {visible.length === 0 ? (
            <EmptyState icon={<Search />} title="No servers match" />
          ) : grouped ? (
            (["workflow", "tool"] as ServerPurpose[]).map((p) => {
              const list = visible.filter((s) => s.purpose === p);
              if (!list.length) return null;
              return (
                <section key={p} className="space-y-2">
                  <h2 className="text-sm font-semibold">
                    {PURPOSE_LABEL[p]}{" "}
                    <span className="text-muted-foreground">({list.length})</span>
                  </h2>
                  <CardGrid
                    servers={list}
                    selection={selection}
                    canManage={canManage}
                    withAdd={false}
                  />
                </section>
              );
            })
          ) : (
            <CardGrid servers={visible} selection={selection} canManage={canManage} withAdd />
          )}
          {canManage && (
            <section className="space-y-2">
              <h2 className="text-sm font-semibold">Provider accounts</h2>
              <ProviderAccountsPanel />
            </section>
          )}
        </>
      )}
    </div>
  );
}
