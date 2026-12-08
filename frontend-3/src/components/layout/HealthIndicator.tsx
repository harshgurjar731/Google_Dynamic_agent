/**
 * Is the platform live? Polls the user-level status (`/api/status`, for the caller's
 * workspace) every UI_HEALTH_POLL_SECONDS and shows a pill linking to /health.
 */
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { statusApi, type StatusResponse } from "@/api/auth";
import { StatusPill } from "@/components/ui/StatusPill";
import { useCurrentUser } from "@/lib/auth";
import type { StatusIdentity } from "@/lib/status";
import { useUiConfig } from "@/lib/uiConfig";

export interface SystemStatus extends StatusResponse {
  headline?: string | undefined;
  components?:
    | Array<{ key: string; name: string; state: string; message?: string; impact?: string }>
    | undefined;
  issues?:
    | Array<{ key: string; name: string; state: string; message?: string; impact?: string }>
    | undefined;
  checked_at?: number | undefined;
}

export const SYSTEM_STATUS_IDENTITY: Record<string, StatusIdentity> = {
  operational: {
    label: "Operational",
    className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400",
    pulse: true,
  },
  degraded: {
    label: "Degraded",
    className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400",
    pulse: true,
  },
  outage: {
    label: "Outage",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  unknown: {
    label: "Unreachable",
    className: "bg-red-500/15 text-red-300 border-red-500/30",
    dot: "bg-red-400",
  },
  checking: {
    label: "Checking",
    className: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dot: "bg-slate-400",
    pulse: true,
  },
};

export function useSystemStatus() {
  const cfg = useUiConfig();
  const user = useCurrentUser();
  const seconds = Math.max(5, Number(cfg.UI_HEALTH_POLL_SECONDS) || 30);
  return useQuery({
    queryKey: ["status", user?.workspace?.id ?? ""],
    queryFn: () => statusApi.get() as Promise<SystemStatus>,
    refetchInterval: seconds * 1000,
    retry: 0,
  });
}

export function HealthIndicator() {
  const { data, isLoading, isError } = useSystemStatus();
  const key = isLoading ? "checking" : isError ? "unknown" : (data?.status ?? "unknown");
  const identity = SYSTEM_STATUS_IDENTITY[key] ?? SYSTEM_STATUS_IDENTITY["unknown"]!;
  const title = isError ? "Can't reach the platform" : (data?.headline ?? identity.label);
  return (
    <Link to="/health" title={title} className="hidden sm:inline-flex">
      <StatusPill identity={identity} />
    </Link>
  );
}
