/**
 * What is wrong with a process document and how to fix it. The same dialog appears wherever a
 * document is uploaded. Four ways out: fix with AI, re-upload a corrected file, download the
 * template, or download the report.
 */
import { useRef } from "react";
import { AlertTriangle, Download, Info, Sparkles, Upload } from "lucide-react";

import type { ValidationProblem, ValidationReport } from "@/api/processes";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

import { StatsLine, TemplateDownloadMenu, TemplateLine } from "./shared";

export function IssueRow({ issue }: { issue: ValidationProblem }) {
  const error = issue.severity === "error";
  return (
    <li className="rounded-md border border-border p-2 text-xs">
      <p className="flex items-start gap-1.5">
        {error ? (
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-400" />
        ) : (
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
        )}
        <span className="font-mono text-muted-foreground">{issue.path}</span>
      </p>
      <p className="mt-0.5">{issue.message}</p>
      {(issue.expected || issue.found) && (
        <p className="mt-0.5 text-muted-foreground">
          {issue.expected && <>Expected {issue.expected}. </>}
          {issue.found && <>Found {issue.found}.</>}
        </p>
      )}
      {issue.fix && <p className="mt-0.5 text-emerald-300">Fix: {issue.fix}</p>}
    </li>
  );
}

export function ReportView({ report }: { report: ValidationReport }) {
  return (
    <div className="space-y-2">
      <p className={report.valid ? "text-sm text-emerald-300" : "text-sm text-red-300"}>
        {report.summary}
      </p>
      <TemplateLine template={report.template} />
      <StatsLine stats={report.stats} />
      <ul className="max-h-[45vh] space-y-1.5 overflow-auto">
        {[...report.errors, ...report.warnings].map((i, k) => (
          <IssueRow key={k} issue={i} />
        ))}
      </ul>
    </div>
  );
}

function downloadReport(report: ValidationReport, name: string) {
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${name || "process"}-report.json`;
  a.click();
  URL.revokeObjectURL(url);
}

export function ValidationReportDialog({
  open,
  onOpenChange,
  report,
  filename,
  conceptId,
  onFixWithAi,
  onReupload,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  report: ValidationReport | null;
  filename?: string | null | undefined;
  conceptId?: string | null | undefined;
  onFixWithAi?: (() => void) | undefined;
  onReupload?: ((file: File) => void) | undefined;
}) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {report?.valid ? "The document is valid" : "The document needs fixing"}
          </DialogTitle>
          <DialogDescription>{filename}</DialogDescription>
        </DialogHeader>
        {report && <ReportView report={report} />}
        <input
          ref={ref}
          type="file"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) onReupload?.(f);
            e.target.value = "";
          }}
        />
        <DialogFooter className="flex-wrap gap-2">
          {report && (
            <Button variant="ghost" onClick={() => downloadReport(report, filename ?? "")}>
              <Download /> Report
            </Button>
          )}
          <TemplateDownloadMenu conceptId={conceptId} templateId={report?.template?.id ?? null} />
          {onReupload && (
            <Button variant="outline" onClick={() => ref.current?.click()}>
              <Upload /> Re-upload
            </Button>
          )}
          {onFixWithAi && !report?.valid && (
            <Button onClick={onFixWithAi}>
              <Sparkles /> Fix with AI
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
