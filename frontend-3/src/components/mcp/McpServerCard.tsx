/** One MCP server on the MCP page (click to open its tools), plus the "Register" card. */
import { Link } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plug, PlugZap, Plus, RefreshCw, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import { toast } from "sonner";

import { mcpApi } from "@/api";
import { errorMessage } from "@/api/client";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { useAllowed } from "@/lib/policy";
import { cn } from "@/lib/utils";

import { HEALTH_LABEL, HEALTH_TONE, healthState, hostOf, type McpServer } from "./servers";

function Metric({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <p className="text-[10px] tracking-wide text-muted-foreground uppercase">{label}</p>
      <p className="text-sm font-medium tabular-nums">{value}</p>
    </div>
  );
}

function FooterButton({
  icon: Icon,
  label,
  onClick,
  danger,
}: {
  icon: typeof Plug;
  label: string;
  onClick: () => void;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onClick();
      }}
      className={cn(
        "flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-accent",
        danger && "hover:text-red-300",
      )}
    >
      <Icon className="h-3.5 w-3.5" /> {label}
    </button>
  );
}

export function McpServerCard({ server }: { server: McpServer }) {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/mcp/servers");
  const act = useMutation({
    mutationFn: async (kind: "disconnect" | "reconnect" | "remove") => {
      if (kind === "disconnect") await mcpApi.disconnect(server.name);
      else if (kind === "reconnect") await mcpApi.reconnect(server.name);
      else await mcpApi.removeServer(server.name);
      return kind;
    },
    onSuccess: (kind) => {
      toast.success(
        `${kind === "disconnect" ? "Disconnected" : kind === "reconnect" ? "Reconnected" : "Removed"} ${server.name}`,
      );
      void qc.invalidateQueries({ queryKey: ["mcp"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const state = healthState(server);
  return (
    <Link
      to="/mcp/$serverName"
      params={{ serverName: server.name }}
      className="flex flex-col gap-3 rounded-xl border border-border bg-card/60 p-4 transition-colors hover:border-primary/50"
    >
      <div className="flex items-start gap-2.5">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/15 text-primary">
          <PlugZap className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{server.name}</p>
          <p className="truncate font-mono text-[11px] text-muted-foreground">
            {hostOf(server.url)}
          </p>
        </div>
        <span className={cn("rounded-full border px-2 py-px text-[10px]", HEALTH_TONE[state])}>
          {HEALTH_LABEL[state]}
        </span>
      </div>
      {server.description && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{server.description}</p>
      )}
      <div className="grid grid-cols-3 gap-2">
        <Metric label="Tools" value={server.toolsCount} />
        <Metric label="Protocol" value={server.protocol} />
        <Metric label="Added" value={<CreatedAt value={server.createdAt} />} />
      </div>
      {canManage && (
        <div className="-mx-1 flex flex-wrap gap-1 border-t border-border pt-2">
          {server.enabled ? (
            <FooterButton icon={Plug} label="Disconnect" onClick={() => act.mutate("disconnect")} />
          ) : (
            <FooterButton
              icon={RefreshCw}
              label="Reconnect"
              onClick={() => act.mutate("reconnect")}
            />
          )}
          {server.enabled && !server.healthy && (
            <FooterButton
              icon={RefreshCw}
              label="Reconnect"
              onClick={() => act.mutate("reconnect")}
            />
          )}
          <FooterButton icon={Trash2} label="Remove" danger onClick={() => act.mutate("remove")} />
        </div>
      )}
    </Link>
  );
}

export function RegisterMcpCard({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex min-h-[180px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border text-sm text-muted-foreground transition-colors hover:border-primary/50 hover:text-foreground"
    >
      <Plus className="h-5 w-5" /> Register an MCP server
    </button>
  );
}
