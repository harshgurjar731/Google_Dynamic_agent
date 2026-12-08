/**
 * Imports a transformation-recommendation file. Each recommendation becomes a process document
 * filed on its L3 node (created under the chosen domain when missing). A preview first shows, per
 * recommendation, the attributes a build needs to choose an agent type that the file does not give.
 */
import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Loader2, Upload } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { processesApi } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";

import { ProcessCascadePicker, indexTree } from "./ProcessCascadePicker";
import { FileDrop } from "./shared";

interface ImportedRow {
  id: string;
  title: string;
  inferred?: string[] | Record<string, unknown> | undefined;
  domain_id?: string | null | undefined;
  path?: string[] | string | undefined;
  concept_id?: string | undefined;
  missing?: string[] | undefined;
}

interface ImportReport {
  shape?: string;
  imported: ImportedRow[];
  needs_domain: Array<
    ImportedRow & { candidates?: Array<{ id: string; label: string; score?: number }> }
  >;
  errors: Array<{ id: string; title: string; error: string }>;
  summary?: string;
}

function asReport(r: Record<string, unknown>): ImportReport {
  return {
    shape: r["shape"] as string | undefined,
    imported: (r["imported"] as ImportedRow[]) ?? [],
    needs_domain: (r["needs_domain"] as ImportReport["needs_domain"]) ?? [],
    errors: (r["errors"] as ImportReport["errors"]) ?? [],
    summary: r["summary"] as string | undefined,
  } as ImportReport;
}

function RecommendationRow({
  row,
  tone,
}: {
  row: ImportedRow & { error?: string; candidates?: Array<{ id: string; label: string }> };
  tone: "ok" | "warn" | "error";
}) {
  const inferred = Array.isArray(row.inferred) ? row.inferred : Object.keys(row.inferred ?? {});
  const path = Array.isArray(row.path) ? row.path.join(" › ") : row.path;
  return (
    <li className="space-y-0.5 px-3 py-2 text-xs">
      <p className="flex items-center gap-1.5 font-medium">
        {tone === "ok" ? (
          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
        ) : (
          <AlertTriangle
            className={tone === "warn" ? "h-3.5 w-3.5 text-amber-400" : "h-3.5 w-3.5 text-red-400"}
          />
        )}
        {row.title} <span className="font-mono text-[10px] text-muted-foreground">{row.id}</span>
      </p>
      {path && <p className="text-muted-foreground">Files under {path}</p>}
      {row.error && <p className="text-red-400">{row.error}</p>}
      {inferred.length > 0 && (
        <p className="text-muted-foreground">
          Not in the file, inferred at build time: {inferred.join(", ")}
        </p>
      )}
      {!!row.missing?.length && <p className="text-amber-400">Missing: {row.missing.join(", ")}</p>}
      {!!row.candidates?.length && (
        <p className="text-muted-foreground">
          Possible domains: {row.candidates.map((c) => c.label).join(", ")}
        </p>
      )}
    </li>
  );
}

function ReportView({ report }: { report: ImportReport }) {
  return (
    <div className="max-h-[40vh] space-y-2 overflow-y-auto">
      {report.summary && <p className="text-sm">{report.summary}</p>}
      <ul className="divide-y divide-border rounded-md border border-border">
        {report.imported.map((r) => (
          <RecommendationRow key={`i-${r.id}`} row={r} tone="ok" />
        ))}
        {report.needs_domain.map((r) => (
          <RecommendationRow
            key={`n-${r.id}`}
            row={{ ...r, error: "Choose a domain to file it under." }}
            tone="warn"
          />
        ))}
        {report.errors.map((r) => (
          <RecommendationRow key={`e-${r.id}`} row={r} tone="error" />
        ))}
      </ul>
    </div>
  );
}

export function RecommendationImportDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const tree = useQuery({
    queryKey: ["processes", "tree"],
    queryFn: processesApi.tree,
    enabled: open,
  });
  const index = useMemo(() => indexTree(tree.data), [tree.data]);
  const [file, setFile] = useState<File | null>(null);
  const [content, setContent] = useState("");
  const [domainId, setDomainId] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportReport | null>(null);
  const [busy, setBusy] = useState<null | "preview" | "save">(null);

  const reset = () => {
    setFile(null);
    setContent("");
    setPreview(null);
  };
  const run = async (save: boolean) => {
    setBusy(save ? "save" : "preview");
    try {
      const r = asReport(
        await processesApi.importRecommendations({
          ...(file ? { file } : { content }),
          ...(domainId ? { domain_id: domainId } : {}),
          save,
        }),
      );
      if (!save) setPreview(r);
      else {
        toast.success(
          r.summary ??
            `Imported ${r.imported.length} recommendation${r.imported.length === 1 ? "" : "s"}.`,
        );
        void qc.invalidateQueries({ queryKey: ["processes"] });
        void qc.invalidateQueries({ queryKey: QK.ontology() });
        if (r.needs_domain.length || r.errors.length) setPreview(r);
        else {
          reset();
          onOpenChange(false);
        }
      }
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) reset();
        onOpenChange(o);
      }}
    >
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Import recommendations</DialogTitle>
          <DialogDescription>
            Each recommendation becomes a process document, filed on its process (created under the
            domain you choose when missing).
          </DialogDescription>
        </DialogHeader>
        {!preview ? (
          <div className="space-y-3">
            <FileDrop
              accept=".json,.yaml,.yml,.csv,.xlsx,.md,.txt"
              onFile={(f) => {
                setFile(f);
                setContent("");
              }}
            >
              <span>{file ? file.name : "Drop a recommendation file, or click to choose one"}</span>
            </FileDrop>
            {!file && (
              <Textarea
                rows={5}
                placeholder="…or paste the recommendations"
                value={content}
                onChange={(e) => setContent(e.target.value)}
              />
            )}
            <div>
              <p className="mb-1 text-xs text-muted-foreground">
                Domain for recommendations whose process is new (optional)
              </p>
              <ProcessCascadePicker index={index} value={domainId} onChange={setDomainId} />
            </div>
          </div>
        ) : (
          <ReportView report={preview} />
        )}
        <DialogFooter>
          {preview && (
            <Button variant="ghost" onClick={() => setPreview(null)}>
              Back
            </Button>
          )}
          {!preview ? (
            <Button disabled={(!file && !content.trim()) || !!busy} onClick={() => void run(false)}>
              {busy === "preview" ? <Loader2 className="animate-spin" /> : <Upload />} Preview
            </Button>
          ) : (
            <Button disabled={!preview.imported.length || !!busy} onClick={() => void run(true)}>
              {busy === "save" && <Loader2 className="animate-spin" />} Import{" "}
              {preview.imported.length}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
