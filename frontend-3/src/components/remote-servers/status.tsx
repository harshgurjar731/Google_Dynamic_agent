/**
 * Status and identity helpers for remote servers and deployments: the state a server is in, its
 * badges, its provider's icon, its purpose and a short relative time.
 */
import { Cloud, Cpu, Globe, Server, Terminal, type LucideIcon } from "lucide-react";

import type { RemoteServer, ServerPurpose } from "@/api/remoteServers";
import { cn } from "@/lib/utils";

export type ServerState = "healthy" | "degraded" | "unreachable" | "unknown";

export const STATE_TONE: Record<string, string> = {
  healthy: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  degraded: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  unreachable: "bg-red-500/15 text-red-300 border-red-500/30",
  unknown: "bg-muted text-muted-foreground border-border",
  queued: "bg-muted text-muted-foreground border-border",
  running: "bg-primary/15 text-primary border-primary/30",
  succeeded: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  failed: "bg-red-500/15 text-red-300 border-red-500/30",
  cancelled: "bg-muted text-muted-foreground border-border",
};

const STATE_LABEL: Record<string, string> = {
  healthy: "Healthy",
  degraded: "Degraded",
  unreachable: "Unreachable",
  unknown: "Not checked",
};

export function serverState(server: Pick<RemoteServer, "last_status">): ServerState {
  const s = server.last_status ?? "";
  return s === "healthy" || s === "degraded" || s === "unreachable" ? s : "unknown";
}

function Pill({
  tone,
  children,
  className,
}: {
  tone: string;
  children: React.ReactNode;
  className?: string | undefined;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium",
        tone,
        className,
      )}
    >
      {children}
    </span>
  );
}

export function ServerStatusBadge({
  status,
  className,
}: {
  status: string | null | undefined;
  className?: string | undefined;
}) {
  const s = status && STATE_LABEL[status] ? status : "unknown";
  return (
    <Pill tone={STATE_TONE[s] ?? STATE_TONE["unknown"]!} className={className}>
      <span className="h-1.5 w-1.5 rounded-full bg-current" />
      {STATE_LABEL[s]}
    </Pill>
  );
}

export function DeploymentStatusBadge({ status }: { status: string }) {
  return <Pill tone={STATE_TONE[status] ?? STATE_TONE["unknown"]!}>{status}</Pill>;
}

const PROVIDER_ICON: Record<string, LucideIcon> = {
  mcp_code_endpoint: Globe,
  http_deploy: Globe,
  ssh: Terminal,
  aws_ec2: Cloud,
  gcp_compute: Cloud,
  azure_vm: Cloud,
  digitalocean: Cloud,
  brev: Cpu,
};

export const providerIcon = (provider: string | null | undefined): LucideIcon =>
  PROVIDER_ICON[provider ?? ""] ?? Server;

export function providerIconFor(provider: string | null | undefined, className = "h-4 w-4") {
  const Icon = providerIcon(provider);
  return <Icon className={className} />;
}

export const PURPOSE_LABEL: Record<ServerPurpose, string> = {
  tool: "Tool deployment",
  workflow: "Workflow deployment",
};

export function PurposeBadge({ purpose }: { purpose: ServerPurpose }) {
  return (
    <Pill
      tone={
        purpose === "tool"
          ? "border-sky-500/30 bg-sky-500/10 text-sky-300"
          : "border-violet-500/30 bg-violet-500/10 text-violet-300"
      }
    >
      {PURPOSE_LABEL[purpose] ?? purpose}
    </Pill>
  );
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "never";
  const t = Date.parse(iso.endsWith("Z") || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(t)) return iso;
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  return d < 30 ? `${d} d ago` : new Date(t).toLocaleDateString();
}
