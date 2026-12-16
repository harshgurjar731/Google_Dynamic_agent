/** `/mcp`: the registered MCP servers — registration, health check-all, bulk remove and a get-started guide. */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { HeartPulse, Loader2, Play, Plus, Search, Server } from "lucide-react";
import { toast } from "sonner";

import { mcpApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { McpServerCard, RegisterMcpCard } from "@/components/mcp/McpServerCard";
import { RegisterMcpDialog } from "@/components/mcp/RegisterMcpDialog";
import { serverList, type McpServer } from "@/components/mcp/servers";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";

export const Route = createFileRoute("/mcp/")({
  head: () => ({ meta: [{ title: "MCP Servers — Agentic AI Design Patterns" }] }),
  component: McpIndexPage,
});

const getId = (s: McpServer) => s.name;
const always = () => true;

function GetStarted({ onRegister }: { onRegister: () => void }) {
  const steps = [
    {
      icon: Plus,
      title: "Register",
      text: "Give the server a name and its URL. The platform connects and reads its tool list.",
    },
    {
      icon: Search,
      title: "Discover",
      text: "Open the server to see each tool, its description and the arguments it takes.",
    },
    {
      icon: Play,
      title: "Try & use",
      text: "Run a tool from the playground, then give agents the server's tools through a connector.",
    },
  ];
  return (
    <div className="rounded-xl border border-border bg-card/60 p-4">
      <p className="mb-3 text-sm font-medium">Get started</p>
      <ol className="grid gap-3 md:grid-cols-3">
        {steps.map((s, i) => (
          <li key={s.title} className="flex gap-3">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
              {i + 1}
            </span>
            <div>
              <p className="flex items-center gap-1.5 text-sm font-medium">
                <s.icon className="h-3.5 w-3.5" /> {s.title}
              </p>
              <p className="text-xs text-muted-foreground">{s.text}</p>
            </div>
          </li>
        ))}
      </ol>
      <Button size="sm" className="mt-3" onClick={onRegister}>
        <Plus /> Register a server
      </Button>
    </div>
  );
}

function McpIndexPage() {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/mcp/servers");
  const q = useQuery({ queryKey: QK.mcpServers(), queryFn: mcpApi.servers });
  const list = useMemo(
    () => serverList(q.data).sort((a, b) => a.name.localeCompare(b.name)),
    [q.data],
  );
  const [open, setOpen] = useState(false);
  const selection = useBulkSelection(list, getId, always, getId, canManage);
  const bulk = useBulkDelete({
    noun: "MCP server",
    deleteOne: mcpApi.removeServer,
    invalidate: [["mcp"]],
    selection,
  });
  const check = useMutation({
    mutationFn: mcpApi.healthCheck,
    onSuccess: async () => {
      toast.success("Health check complete.");
      await qc.invalidateQueries({ queryKey: ["mcp"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Integrations"
        title="MCP Servers"
        description="Model Context Protocol servers the Tool Service talks to. Their tools can be run here and given to agents. Connectors in the Connector Registry are listed separately; add one here from its card there."
        actions={
          <div className="flex gap-2">
            <Button
              variant="outline"
              disabled={check.isPending || !list.length}
              onClick={() => check.mutate()}
            >
              {check.isPending ? <Loader2 className="animate-spin" /> : <HeartPulse />} Check all
            </Button>
            {canManage && (
              <Button onClick={() => setOpen(true)}>
                <Plus /> Register server
              </Button>
            )}
          </div>
        }
      />
      {q.isLoading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <div className="space-y-4">
          <EmptyState
            icon={<Server />}
            title="No MCP servers registered"
            description="Register one to browse and run its tools."
          />
          {canManage && <GetStarted onRegister={() => setOpen(true)} />}
        </div>
      ) : (
        <>
          <BulkActionBar
            selection={selection}
            noun="MCP server"
            onDelete={bulk.run}
            deleting={bulk.running}
          />
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {list.map((s) => (
              <SelectableItem key={s.name} selection={selection} id={s.name} item={s}>
                <McpServerCard server={s} />
              </SelectableItem>
            ))}
            {canManage && <RegisterMcpCard onClick={() => setOpen(true)} />}
          </div>
        </>
      )}
      <RegisterMcpDialog open={open} onOpenChange={setOpen} />
    </div>
  );
}
