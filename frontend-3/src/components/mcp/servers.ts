/**
 * Helpers for MCP registry records as the Tool Service's MCP manager reports them
 * (`{name, url, protocol, enabled, healthy, description, tools_count, created_at}`), normalising
 * older shapes (`connected`, `status`, `tool_count`).
 */
import type { McpServer as ApiServer, McpTool as ApiTool } from "@/api";

export interface McpServer {
  name: string;
  url: string;
  protocol: string;
  description: string;
  enabled: boolean;
  healthy: boolean;
  toolsCount: number;
  createdAt: string | null;
}

export interface McpTool {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
}

function rec(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
}

export function serverList(raw: ApiServer[] | unknown): McpServer[] {
  const list = Array.isArray(raw) ? raw : [];
  return list.map((x) => {
    const r = rec(x);
    const healthy =
      r["healthy"] ?? r["connected"] ?? (r["status"] === "healthy" || r["status"] === "connected");
    return {
      name: String(r["name"] ?? ""),
      url: String(r["url"] ?? ""),
      protocol: String(r["protocol"] ?? "mcp-v1"),
      description: String(r["description"] ?? ""),
      enabled: r["enabled"] !== false,
      healthy: !!healthy,
      toolsCount: Number(r["tools_count"] ?? r["tool_count"] ?? 0),
      createdAt:
        (r["created_at"] as string | undefined) ??
        (r["registered_at"] as string | undefined) ??
        null,
    };
  });
}

export function toolList(raw: ApiTool[] | unknown): McpTool[] {
  const list = Array.isArray(raw) ? raw : [];
  return list.map((x) => {
    const r = rec(x);
    return {
      name: String(r["name"] ?? ""),
      description: String(r["description"] ?? ""),
      inputSchema: toolSchema(r),
    };
  });
}

export function toolSchema(tool: Record<string, unknown>): Record<string, unknown> {
  return rec(tool["inputSchema"] ?? tool["input_schema"] ?? tool["parameters"]);
}

/** A JSON template of the tool's arguments for the playground. */
export function argumentSkeleton(schema: Record<string, unknown>): Record<string, unknown> {
  const props = rec(schema["properties"]);
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(props)) {
    const p = rec(v);
    if (p["default"] !== undefined) out[k] = p["default"];
    else if (Array.isArray(p["enum"]) && p["enum"].length) out[k] = p["enum"][0];
    else
      out[k] =
        (
          { string: "", number: 0, integer: 0, boolean: false, array: [], object: {} } as Record<
            string,
            unknown
          >
        )[String(p["type"])] ?? null;
  }
  return out;
}

export function toolCount(s: Pick<McpServer, "toolsCount">): number {
  return s.toolsCount;
}

export type HealthState = "healthy" | "unhealthy" | "disabled";

export function healthState(s: Pick<McpServer, "enabled" | "healthy">): HealthState {
  if (!s.enabled) return "disabled";
  return s.healthy ? "healthy" : "unhealthy";
}

export const HEALTH_TONE: Record<HealthState, string> = {
  healthy: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  unhealthy: "bg-red-500/15 text-red-300 border-red-500/30",
  disabled: "bg-slate-500/15 text-slate-300 border-slate-500/30",
};

export const HEALTH_LABEL: Record<HealthState, string> = {
  healthy: "Healthy",
  unhealthy: "Unreachable",
  disabled: "Disconnected",
};

export function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}
