/**
 * `/mcp/$serverName`: one MCP server — its tools, a playground to run a tool, its registry entry,
 * and disconnect, reconnect, health check and remove. The Tool Service does not persist health or
 * tools, so after it restarts servers read as unreachable until checked.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import {
  ChevronLeft,
  Copy,
  HeartPulse,
  Loader2,
  Play,
  Plug,
  PlugZap,
  Server,
  Trash2,
  Wrench,
} from "lucide-react";
import { toast } from "sonner";

import { mcpApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import {
  argumentSkeleton,
  HEALTH_LABEL,
  HEALTH_TONE,
  healthState,
  serverList,
  toolList,
  type McpServer,
  type McpTool,
} from "@/components/mcp/servers";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { PageHeader } from "@/components/shared/PageHeader";
import { SectionCard } from "@/components/shared/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useAllowed } from "@/lib/policy";

export const Route = createFileRoute("/mcp/$serverName")({
  head: () => ({ meta: [{ title: "MCP Server — Agentic AI Design Patterns" }] }),
  component: McpServerPage,
});

function CopyAddress({ url }: { url: string }) {
  return (
    <button
      type="button"
      className="inline-flex items-center gap-1.5 font-mono text-xs text-muted-foreground hover:text-foreground"
      onClick={() => {
        void navigator.clipboard.writeText(url).then(() => toast.success("URL copied."));
      }}
    >
      {url} <Copy className="h-3 w-3" />
    </button>
  );
}

function ToolsCard({
  tools,
  loading,
  error,
  onTry,
}: {
  tools: McpTool[];
  loading: boolean;
  error: unknown;
  onTry: (name: string) => void;
}) {
  return (
    <SectionCard icon={Wrench} title={`Tools (${tools.length})`}>
      {loading ? (
        <Skeleton className="h-24" />
      ) : error ? (
        <p className="text-sm text-red-400">{errorMessage(error)}</p>
      ) : tools.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          The server reports no tools. Check its health, or reconnect it.
        </p>
      ) : (
        <ul className="divide-y divide-border">
          {tools.map((t) => {
            const props = Object.keys(
              (t.inputSchema["properties"] as Record<string, unknown> | undefined) ?? {},
            );
            return (
              <li key={t.name} className="flex items-start gap-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="font-mono text-sm">{t.name}</p>
                  {t.description && (
                    <p className="text-xs text-muted-foreground">{t.description}</p>
                  )}
                  {props.length > 0 && (
                    <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                      ({props.join(", ")})
                    </p>
                  )}
                </div>
                <Button size="sm" variant="ghost" onClick={() => onTry(t.name)}>
                  <Play /> Try
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </SectionCard>
  );
}

function PlaygroundCard({
  server,
  tools,
  tool,
  setTool,
}: {
  server: string;
  tools: McpTool[];
  tool: string;
  setTool: (t: string) => void;
}) {
  const current = tools.find((t) => t.name === tool);
  const [args, setArgs] = useState("{}");
  const [result, setResult] = useState<unknown>(null);
  useEffect(() => {
    setArgs(JSON.stringify(current ? argumentSkeleton(current.inputSchema) : {}, null, 2));
    setResult(null);
  }, [current]);
  const run = useMutation({
    mutationFn: () => {
      let parsed: unknown;
      try {
        parsed = JSON.parse(args || "{}");
      } catch {
        throw new Error("The arguments are not valid JSON.");
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
        throw new Error("The arguments must be a JSON object.");
      return mcpApi.execute(server, tool, parsed as Record<string, unknown>);
    },
    onSuccess: setResult,
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <SectionCard
      icon={Play}
      title="Playground"
      description="Run a tool on this server with your own arguments."
    >
      <div className="space-y-2">
        <Select value={tool} onValueChange={setTool}>
          <SelectTrigger className="h-8">
            <SelectValue placeholder="Choose a tool" />
          </SelectTrigger>
          <SelectContent>
            {tools.map((t) => (
              <SelectItem key={t.name} value={t.name}>
                {t.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Textarea
          value={args}
          onChange={(e) => setArgs(e.target.value)}
          rows={6}
          className="font-mono text-xs"
          spellCheck={false}
        />
        <Button size="sm" disabled={!tool || run.isPending} onClick={() => run.mutate()}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />} Run
        </Button>
        {result !== null && (
          <CodeBlock code={JSON.stringify(result, null, 2)} language="json" maxHeight={360} />
        )}
      </div>
    </SectionCard>
  );
}

function RegistryCard({ server }: { server: McpServer }) {
  const state = healthState(server);
  return (
    <SectionCard icon={Server} title="Registry entry">
      <dl className="grid grid-cols-[7rem_1fr] gap-y-1.5 text-sm">
        <dt className="text-muted-foreground">Name</dt>
        <dd className="font-mono text-xs">{server.name}</dd>
        <dt className="text-muted-foreground">Address</dt>
        <dd>
          <CopyAddress url={server.url} />
        </dd>
        <dt className="text-muted-foreground">Protocol</dt>
        <dd className="text-xs">{server.protocol}</dd>
        <dt className="text-muted-foreground">State</dt>
        <dd>
          <Badge variant="outline" className={HEALTH_TONE[state]}>
            {HEALTH_LABEL[state]}
          </Badge>
        </dd>
        <dt className="text-muted-foreground">Registered</dt>
        <dd className="text-xs">
          <CreatedAt value={server.createdAt} />
        </dd>
      </dl>
      <p className="mt-3 text-[11px] text-muted-foreground">
        Health and tools are not stored by the Tool Service; after it restarts, run a health check.
      </p>
    </SectionCard>
  );
}

function McpServerPage() {
  const { serverName } = Route.useParams();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/mcp/servers");
  const servers = useQuery({ queryKey: QK.mcpServers(), queryFn: mcpApi.servers });
  const server = useMemo(
    () => serverList(servers.data).find((s) => s.name === serverName),
    [servers.data, serverName],
  );
  const toolsQ = useQuery({
    queryKey: QK.mcpServerTools(serverName),
    queryFn: () => mcpApi.tools(serverName),
    enabled: !!server,
  });
  const tools = useMemo(() => toolList(toolsQ.data), [toolsQ.data]);
  const [tool, setTool] = useState("");
  useEffect(() => {
    if (!tool && tools[0]) setTool(tools[0].name);
  }, [tool, tools]);
  usePageCrumbs(server ? [{ label: "MCP Servers", to: "/mcp" }, { label: server.name }] : null);

  const act = useMutation({
    mutationFn: async (kind: "disconnect" | "reconnect" | "check" | "remove") => {
      if (kind === "disconnect") await mcpApi.disconnect(serverName);
      else if (kind === "reconnect") await mcpApi.reconnect(serverName);
      else if (kind === "check") await mcpApi.healthCheck();
      else await mcpApi.removeServer(serverName);
      return kind;
    },
    onSuccess: async (kind) => {
      toast.success(
        {
          disconnect: "Disconnected.",
          reconnect: "Reconnected.",
          check: "Health check complete.",
          remove: `Removed ${serverName}.`,
        }[kind],
      );
      await qc.invalidateQueries({ queryKey: ["mcp"] });
      if (kind === "remove") void navigate({ to: "/mcp" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (servers.isLoading) return <Skeleton className="h-96" />;
  if (servers.error)
    return <ErrorState error={servers.error} onRetry={() => void servers.refetch()} />;
  if (!server)
    return (
      <EmptyState
        icon={<Server />}
        title="MCP server not found"
        description="It may have been removed."
        action={
          <Button asChild variant="outline">
            <Link to="/mcp">Back to MCP servers</Link>
          </Button>
        }
      />
    );

  return (
    <div className="space-y-5">
      <Link
        to="/mcp"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> MCP Servers
      </Link>
      <PageHeader
        title={server.name}
        description={server.description || <CopyAddress url={server.url} />}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={act.isPending}
              onClick={() => act.mutate("check")}
            >
              <HeartPulse /> Health check
            </Button>
            {canManage &&
              (server.enabled ? (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={act.isPending}
                  onClick={() => act.mutate("disconnect")}
                >
                  <Plug /> Disconnect
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={act.isPending}
                  onClick={() => act.mutate("reconnect")}
                >
                  <PlugZap /> Reconnect
                </Button>
              ))}
            {canManage && (
              <Button
                size="sm"
                variant="outline"
                className="text-red-400"
                disabled={act.isPending}
                onClick={() => {
                  if (
                    window.confirm(
                      `Remove ${server.name} from the registry? Agents using its tools lose them.`,
                    )
                  )
                    act.mutate("remove");
                }}
              >
                <Trash2 /> Remove
              </Button>
            )}
          </div>
        }
      />
      <div className="grid gap-5 lg:grid-cols-[1fr_360px]">
        <div className="space-y-5">
          <ToolsCard
            tools={tools}
            loading={toolsQ.isLoading}
            error={toolsQ.error}
            onTry={setTool}
          />
          {tools.length > 0 && (
            <PlaygroundCard server={serverName} tools={tools} tool={tool} setTool={setTool} />
          )}
        </div>
        <RegistryCard server={server} />
      </div>
    </div>
  );
}
