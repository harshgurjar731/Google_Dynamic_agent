/**
 * How a synthesised tool or activity was verified and versioned: the verification report with its
 * test cases, the output contract later steps rely on, and the version history with rollback.
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileCheck2,
  History,
  Loader2,
  RotateCcw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { toolsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { SectionCard } from "@/components/shared/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { Tool, ToolAttempt, ToolCaseReport, ToolReport } from "@/types";

function pretty(v: unknown): string {
  if (v === undefined) return "—";
  return typeof v === "string" ? v : JSON.stringify(v, null, 2);
}

const ORIGIN_LABEL: Record<string, string> = {
  example: "Worked example",
  regression: "Failing input",
  property: "Property",
  edge: "Edge case",
  fixture: "HTTP fixture",
};

export function CaseRow({ c }: { c: ToolCaseReport }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="rounded-md border border-border">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left text-xs"
        onClick={() => setOpen((o) => !o)}
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0" />
        )}
        {c.ok ? (
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
        ) : (
          <XCircle className="h-3.5 w-3.5 shrink-0 text-red-400" />
        )}
        <span className="font-mono">{c.case_id}</span>
        {c.origin && (
          <Badge variant="outline" className="text-[10px]">
            {ORIGIN_LABEL[c.origin] ?? c.origin}
          </Badge>
        )}
        {c.expectation && (
          <span className="min-w-0 truncate text-muted-foreground">{c.expectation}</span>
        )}
      </button>
      {open && (
        <div className="space-y-2 border-t border-border p-2.5">
          {c.detail && (
            <p
              className={cn("text-xs break-words", c.ok ? "text-muted-foreground" : "text-red-400")}
            >
              {c.detail}
            </p>
          )}
          <div className="grid gap-2 md:grid-cols-3">
            <div>
              <p className="mb-1 text-[10px] text-muted-foreground uppercase">Input</p>
              <CodeBlock code={pretty(c.input)} maxHeight={180} copy={false} />
            </div>
            <div>
              <p className="mb-1 text-[10px] text-muted-foreground uppercase">Expected</p>
              <CodeBlock code={pretty(c.expected)} maxHeight={180} copy={false} />
            </div>
            <div>
              <p className="mb-1 text-[10px] text-muted-foreground uppercase">Actual</p>
              <CodeBlock code={pretty(c.actual)} maxHeight={180} copy={false} />
            </div>
          </div>
        </div>
      )}
    </li>
  );
}

function AttemptRow({ a }: { a: ToolAttempt }) {
  return (
    <li className="flex items-start gap-2 text-xs">
      {a.ok ? (
        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
      ) : (
        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-400" />
      )}
      <span className="shrink-0 tabular-nums text-muted-foreground">#{a.n}</span>
      <span className="shrink-0 font-mono">{a.stage}</span>
      {a.diagnostic && (
        <span className="min-w-0 break-words text-muted-foreground">{a.diagnostic}</span>
      )}
      {a.model && (
        <span className="ml-auto shrink-0 font-mono text-[10px] text-muted-foreground">
          {a.model}
        </span>
      )}
    </li>
  );
}

export function VerificationReportPanel({ report }: { report: ToolReport | null | undefined }) {
  if (!report) {
    return (
      <SectionCard icon={ShieldCheck} title="Verification">
        <p className="text-sm text-muted-foreground">
          No verification report was recorded for this version.
        </p>
      </SectionCard>
    );
  }
  const cases = report.cases ?? [];
  const passed = cases.filter((c) => c.ok).length;
  const history = Array.isArray(report.history) ? report.history : [];
  const note = typeof report.history === "string" ? report.history : null;
  return (
    <SectionCard
      icon={ShieldCheck}
      title="Verification"
      description={
        cases.length
          ? `${passed} of ${cases.length} cases passed${report.attempts ? ` after ${report.attempts} attempt${report.attempts === 1 ? "" : "s"}` : ""}${report.elapsed_seconds ? ` in ${report.elapsed_seconds}s` : ""}.`
          : note
            ? `Recorded as: ${note}.`
            : undefined
      }
      actions={
        report.model ? (
          <span className="font-mono text-[11px] text-muted-foreground">{report.model}</span>
        ) : undefined
      }
    >
      <div className="space-y-3">
        {report.weak_plan && (
          <p className="flex items-center gap-1.5 text-xs text-amber-400">
            <AlertTriangle className="h-3.5 w-3.5" /> The test plan was thin: few cases could be
            checked.
          </p>
        )}
        {!!report.warnings?.length && (
          <ul className="space-y-1">
            {report.warnings.map((w, i) => (
              <li key={i} className="flex items-start gap-1.5 text-xs text-amber-400">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {w}
              </li>
            ))}
          </ul>
        )}
        {!!report.corrected_examples?.length && (
          <div className="text-xs">
            <p className="mb-1 text-muted-foreground">
              Worked examples corrected during verification:
            </p>
            <ul className="space-y-1">
              {report.corrected_examples.map((c) => (
                <li key={c.case_id} className="font-mono">
                  {c.case_id}: {pretty(c.was)} → {pretty(c.now)}
                </li>
              ))}
            </ul>
          </div>
        )}
        {cases.length > 0 && (
          <ul className="space-y-1.5">
            {cases.map((c) => (
              <CaseRow key={c.case_id} c={c} />
            ))}
          </ul>
        )}
        {history.length > 0 && (
          <div>
            <p className="mb-1 text-[11px] text-muted-foreground uppercase">Attempts</p>
            <ul className="space-y-1">
              {history.map((a) => (
                <AttemptRow key={a.n} a={a} />
              ))}
            </ul>
          </div>
        )}
      </div>
    </SectionCard>
  );
}

export function OutputContractPanel({ tool }: { tool: Tool }) {
  const schema = tool.output_schema ?? tool.spec?.output_schema ?? null;
  return (
    <SectionCard
      icon={FileCheck2}
      title="Output contract"
      description="The shape later workflow steps rely on. A new version must keep it."
    >
      {schema ? (
        <CodeBlock code={JSON.stringify(schema, null, 2)} maxHeight={320} language="json" />
      ) : (
        <p className="text-sm text-muted-foreground">
          No output schema is declared
          {tool.spec?.expected_output_shape
            ? `; expected shape: ${tool.spec.expected_output_shape}`
            : "."}
        </p>
      )}
    </SectionCard>
  );
}

const STATUS_TONE: Record<string, string> = {
  approved: "text-emerald-400 border-emerald-500/30",
  pending_approval: "text-amber-400 border-amber-500/30",
  rejected: "text-red-400 border-red-500/30",
};

export function VersionHistoryPanel({
  tool,
  basePath,
}: {
  tool: Tool;
  basePath: "/tools" | "/workflows/activities";
}) {
  const qc = useQueryClient();
  const versions = useQuery({
    queryKey: QK.toolVersions(tool.name),
    queryFn: () => toolsApi.versions(tool.name),
  });
  const [busy, setBusy] = useState<string | null>(null);

  const activate = async (v: Tool) => {
    setBusy(v.id);
    try {
      await toolsApi.activate(v.id);
      toast.success(`Version ${v.version ?? v.version_no ?? ""} is now active.`);
      await qc.invalidateQueries({ queryKey: QK.tools() });
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const list = versions.data ?? [];
  return (
    <SectionCard
      icon={History}
      title="Versions"
      description="Activate an earlier version to roll back."
    >
      {versions.isLoading ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading…
        </p>
      ) : versions.error ? (
        <p className="text-sm text-red-400">{errorMessage(versions.error)}</p>
      ) : list.length === 0 ? (
        <p className="text-sm text-muted-foreground">No versions recorded.</p>
      ) : (
        <ul className="divide-y divide-border">
          {list.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <Link
                to={`${basePath}/$id` as never}
                params={{ id: v.id } as never}
                className={cn("font-mono hover:underline", v.id === tool.id && "font-semibold")}
              >
                v{v.version ?? v.version_no}
              </Link>
              {v.is_active && (
                <Badge variant="outline" className="border-primary/40 text-[10px] text-primary">
                  active
                </Badge>
              )}
              {v.status && (
                <Badge variant="outline" className={cn("text-[10px]", STATUS_TONE[v.status])}>
                  {v.status.replace("_", " ")}
                </Badge>
              )}
              <CreatedAt value={v.created_at} />
              {!v.is_active && v.status === "approved" && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto h-7"
                  disabled={!!busy}
                  onClick={() => void activate(v)}
                >
                  {busy === v.id ? <Loader2 className="animate-spin" /> : <RotateCcw />} Activate
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </SectionCard>
  );
}
