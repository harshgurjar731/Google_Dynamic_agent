/** Status badges for whether a server is reachable and how healthy it is. */
import { StatusPill } from "@/components/ui/StatusPill";
import type { StatusIdentity } from "@/lib/status";

export type ReachState = "reachable" | "unreachable" | "checking" | "unknown";
export type HealthState = "healthy" | "degraded" | "unhealthy" | "unknown";

const GOOD = "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
const WARN = "bg-amber-500/15 text-amber-300 border-amber-500/30";
const BAD = "bg-red-500/15 text-red-300 border-red-500/30";
const IDLE = "bg-slate-500/15 text-slate-300 border-slate-500/30";

const REACH: Record<ReachState, StatusIdentity> = {
  reachable: { label: "Reachable", className: GOOD, dot: "bg-emerald-400", pulse: true },
  unreachable: { label: "Unreachable", className: BAD, dot: "bg-red-400" },
  checking: { label: "Checking", className: IDLE, dot: "bg-slate-400", pulse: true },
  unknown: { label: "Not checked", className: IDLE, dot: "bg-slate-400" },
};

const HEALTH: Record<HealthState, StatusIdentity> = {
  healthy: { label: "Healthy", className: GOOD, dot: "bg-emerald-400" },
  degraded: { label: "Degraded", className: WARN, dot: "bg-amber-400" },
  unhealthy: { label: "Unhealthy", className: BAD, dot: "bg-red-400" },
  unknown: { label: "Unknown", className: IDLE, dot: "bg-slate-400" },
};

export function ReachabilityBadge({
  state,
  label,
}: {
  state: ReachState | null | undefined;
  label?: string;
}) {
  return <StatusPill identity={REACH[state ?? "unknown"] ?? REACH.unknown} label={label} />;
}

export function HealthBadge({
  state,
  label,
}: {
  state: HealthState | string | null | undefined;
  label?: string;
}) {
  const key = (state ?? "unknown") as HealthState;
  return <StatusPill identity={HEALTH[key] ?? HEALTH.unknown} label={label} />;
}
