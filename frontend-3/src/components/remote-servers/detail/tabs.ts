/**
 * The tabs a server offers, which depend on its purpose and transport. The detail page falls back
 * to the overview for an unknown tab.
 */
import type { RemoteServer, RemoteWorkflow } from "@/api/remoteServers";

export const SERVER_TABS = {
  overview: "Overview",
  workflows: "Workflows",
  tools: "Tools",
  console: "Console",
  deployments: "Deployments",
  settings: "Settings",
} as const;

export type ServerTab = keyof typeof SERVER_TABS;

export function tabsFor(server: Pick<RemoteServer, "purpose" | "transport">): ServerTab[] {
  if (server.purpose === "tool") return ["overview", "tools", "deployments", "settings"];
  if (server.transport === "ssh")
    return ["overview", "workflows", "console", "deployments", "settings"];
  return ["overview", "workflows", "deployments", "settings"];
}

export const isServerTab = (v: unknown): v is ServerTab =>
  typeof v === "string" && v in SERVER_TABS;

/** Running containers across the workflows unpacked on the server. */
export const containersUp = (workflows: RemoteWorkflow[] | null | undefined) =>
  (workflows ?? []).reduce(
    (n, w) => n + w.containers.filter((c) => c.state === "running").length,
    0,
  );
