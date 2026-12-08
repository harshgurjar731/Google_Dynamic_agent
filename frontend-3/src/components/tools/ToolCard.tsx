/**
 * A card for one tool or activity: name, description (taken from the schema, since Tool Service
 * records have no top-level description), parameter count, status, purpose and created date.
 */
import { Link } from "@tanstack/react-router";
import { Cog, Server, Workflow, Wrench } from "lucide-react";

import { CreatedAt } from "@/components/shared/CreatedAt";
import { Badge } from "@/components/ui/badge";
import { StatusPill } from "@/components/ui/StatusPill";
import { statusFrom, TOOL_SOURCE_IDENTITY, toolSource, type StatusIdentity } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { Tool } from "@/types";

import { inputSchemaOf } from "./paramForm";

const TOOL_STATUS_IDENTITY: Record<string, StatusIdentity> = {
  approved: {
    label: "Approved",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  active: {
    label: "Active",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
  },
  pending_approval: {
    label: "Pending",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
  },
  pending: {
    label: "Pending",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
  },
  rejected: {
    label: "Rejected",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
};

export function toolStatusIdentity(status: string | null | undefined): StatusIdentity {
  return statusFrom(TOOL_STATUS_IDENTITY, status);
}

/** The argument properties as [name, schema] pairs. */
export function schemaEntries(tool: Tool): [string, Record<string, unknown>][] {
  const props = inputSchemaOf(tool)["properties"];
  if (!props || typeof props !== "object") return [];
  return Object.entries(props as Record<string, unknown>).map(([k, v]) => [
    k,
    v && typeof v === "object" ? (v as Record<string, unknown>) : {},
  ]);
}

/** The description: the record's own, else the function schema's, else the spec's. */
export function toolDescription(tool: Tool): string {
  if (tool.description) return tool.description;
  const schema = (tool.schema ?? {}) as Record<string, unknown>;
  const fn = schema["function"] as Record<string, unknown> | undefined;
  const fromSchema = fn?.["description"] ?? schema["description"];
  if (typeof fromSchema === "string" && fromSchema) return fromSchema;
  return tool.spec?.description ?? "";
}

export function paramCount(tool: Tool): number {
  return schemaEntries(tool).length;
}

export function ToolCard({ tool, className }: { tool: Tool; className?: string | undefined }) {
  const source = tool.source ?? toolSource(tool.id);
  const activity = tool.purpose === "activity";
  const Icon =
    source === "native" ? Server : source === "builtin" ? Cog : activity ? Workflow : Wrench;
  const description = toolDescription(tool);
  const params = paramCount(tool);
  const to = activity ? "/workflows/activities/$id" : "/tools/$id";

  return (
    <Link
      to={to as never}
      params={{ id: tool.id } as never}
      className={cn(
        "group flex h-full flex-col gap-2 rounded-xl border border-border bg-card p-4 transition-colors hover:border-primary/40",
        className,
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
          <span className="truncate font-mono text-sm font-semibold group-hover:text-primary">
            {tool.name}
          </span>
          {tool.version && (
            <span className="shrink-0 text-[11px] text-muted-foreground">v{tool.version}</span>
          )}
        </div>
        {source === "dynamic" ? (
          <StatusPill identity={toolStatusIdentity(tool.status)} size="xs" />
        ) : (
          <StatusPill identity={TOOL_SOURCE_IDENTITY[source]} size="xs" />
        )}
      </div>
      <p className="line-clamp-2 min-h-[2.5em] text-xs text-muted-foreground">
        {description || "No description."}
      </p>
      <div className="mt-auto flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className="text-[10px]">
          {params} param{params === 1 ? "" : "s"}
        </Badge>
        <Badge variant="outline" className="text-[10px] capitalize">
          {activity ? "activity" : "agent tool"}
        </Badge>
        {tool.side_effects && tool.side_effects !== "none" && (
          <Badge variant="outline" className="border-amber-500/30 text-[10px] text-amber-400">
            {tool.side_effects}
          </Badge>
        )}
        {tool.mcp_published && (
          <Badge variant="outline" className="text-[10px]">
            MCP
          </Badge>
        )}
        <CreatedAt value={tool.created_at} className="ml-auto" />
      </div>
    </Link>
  );
}
