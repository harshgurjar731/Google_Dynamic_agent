/**
 * A diagnostics run: a summary line, then one row per check (pass, warn, fail, skip), plus the host
 * facts SSH checks collect.
 */
import { CheckCircle2, CircleSlash, TriangleAlert, XCircle } from "lucide-react";

import type { CheckResult } from "@/api/remoteServers";

import { ServerStatusBadge, timeAgo } from "./status";

const ICON = {
  pass: <CheckCircle2 className="h-4 w-4 text-emerald-400" />,
  warn: <TriangleAlert className="h-4 w-4 text-amber-400" />,
  fail: <XCircle className="h-4 w-4 text-red-400" />,
  skip: <CircleSlash className="h-4 w-4 text-muted-foreground" />,
} as const;

const FACT_LABELS: Array<[string, string]> = [
  ["os", "OS"],
  ["kernel", "Kernel"],
  ["arch", "Architecture"],
  ["cpus", "CPUs"],
  ["mem_total_mb", "Memory (MB)"],
  ["mem_avail_mb", "Available (MB)"],
  ["disk_free_mb", "Disk free (MB)"],
  ["load", "Load"],
  ["uptime", "Uptime"],
  ["python", "Python"],
  ["docker", "Docker"],
  ["compose", "Compose"],
  ["docker_access", "Docker access"],
  ["deploy_path", "Deploy path"],
  ["deploy_writable", "Deploy path writable"],
];

export function HostFacts({ system }: { system: Record<string, string> | null | undefined }) {
  const rows = FACT_LABELS.filter(([k]) => system?.[k]);
  if (!rows.length) return null;
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 rounded-md border border-border bg-muted/20 p-3 text-xs">
      {rows.map(([k, label]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="font-mono break-all">{system?.[k]}</dd>
        </div>
      ))}
    </dl>
  );
}

export function CheckReportView({ report }: { report: CheckResult | null | undefined }) {
  if (!report) return <p className="text-sm text-muted-foreground">Not checked yet.</p>;
  const counts = report.checks.reduce<Record<string, number>>(
    (acc, c) => ({ ...acc, [c.status]: (acc[c.status] ?? 0) + 1 }),
    {},
  );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <ServerStatusBadge status={report.status} />
        <span className="text-muted-foreground">
          {[
            counts["pass"] && `${counts["pass"]} passed`,
            counts["warn"] && `${counts["warn"]} warnings`,
            counts["fail"] && `${counts["fail"]} failed`,
            counts["skip"] && `${counts["skip"]} skipped`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
        {report.checked_at && (
          <span className="ml-auto text-xs text-muted-foreground">
            {timeAgo(report.checked_at)}
            {report.duration_ms != null ? ` · ${report.duration_ms} ms` : ""}
          </span>
        )}
      </div>
      <ul className="divide-y divide-border rounded-md border border-border">
        {report.checks.map((c, i) => (
          <li key={`${c.id}:${i}`} className="flex items-start gap-2 px-3 py-2 text-sm">
            <span className="mt-0.5">{ICON[c.status as keyof typeof ICON] ?? ICON.skip}</span>
            <span className="w-40 shrink-0 font-medium">{c.label}</span>
            <span className="min-w-0 flex-1 break-words text-muted-foreground">{c.detail}</span>
          </li>
        ))}
      </ul>
      <HostFacts system={report.system} />
    </div>
  );
}
