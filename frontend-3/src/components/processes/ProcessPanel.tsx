/**
 * The right-hand panel of the Processes page for a process or subprocess: its active document, every
 * version with its status, and what was built with it.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, Loader2, Pencil, Sparkles, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { downloadFrom, errorMessage } from "@/api/client";
import { processesApi, type ProcessDocument } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";

import { NodeFormDialog } from "./NodeFormDialog";
import { DocumentStatusBadge, FileDrop, StatsLine, TemplateDownloadMenu } from "./shared";
import { useDocumentIngest } from "./useDocumentIngest";

interface ControlRow {
  label: string;
  kind: string;
}

/** Controls in either shape: a v1/v2 list, or the v3 `{business, technical}` object. */
export function controlList(content: unknown): ControlRow[] {
  const c = (content as Record<string, unknown> | null)?.["controls"];
  const name = (x: unknown) =>
    typeof x === "string"
      ? x
      : String(
          (x as Record<string, unknown>)?.["name"] ??
            (x as Record<string, unknown>)?.["id"] ??
            JSON.stringify(x),
        );
  if (Array.isArray(c)) return c.map((x) => ({ label: name(x), kind: "" }));
  if (c && typeof c === "object") {
    const o = c as Record<string, unknown>;
    return [
      ...((o["business"] as unknown[]) ?? []).map((x) => ({
        label: name(x),
        kind: "Business · mandatory",
      })),
      ...((o["technical"] as unknown[]) ?? []).map((x) => ({ label: name(x), kind: "Technical" })),
    ];
  }
  return [];
}

function DocumentSummary({ doc }: { doc: ProcessDocument }) {
  const content = doc.content as Record<string, unknown> | undefined;
  const controls = controlList(content);
  const stages = (content?.["stages"] as unknown[]) ?? [];
  return (
    <div className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex items-center gap-2">
        <p className="font-medium">{doc.title || doc.filename}</p>
        <DocumentStatusBadge status={doc.status} active={doc.is_active} />
        <span className="text-xs text-muted-foreground">v{doc.version}</span>
      </div>
      {doc.summary && <p className="text-xs text-muted-foreground">{doc.summary}</p>}
      <StatsLine stats={doc.stats} />
      {stages.length > 0 && (
        <p className="text-xs">
          <span className="text-muted-foreground">Stages:</span>{" "}
          {stages
            .map((s) =>
              typeof s === "string" ? s : String((s as Record<string, unknown>)["name"] ?? ""),
            )
            .join(" → ")}
        </p>
      )}
      {controls.length > 0 && (
        <ul className="space-y-0.5 text-xs">
          {controls.slice(0, 12).map((c, i) => (
            <li key={i}>
              {c.label}{" "}
              {c.kind && <span className="text-[10px] text-muted-foreground">({c.kind})</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function UsageList({ conceptId }: { conceptId: string }) {
  const usage = useQuery({
    queryKey: ["processes", "usage", conceptId],
    queryFn: () => processesApi.usage({ concept_id: conceptId, limit: 50 }),
  });
  const rows = usage.data ?? [];
  if (!rows.length)
    return <p className="text-xs text-muted-foreground">Nothing has been built with it yet.</p>;
  return (
    <ul className="space-y-1 text-xs">
      {rows.map((u, i) => (
        <li key={i} className="flex gap-2">
          <span className="text-muted-foreground">{u.subject_type}</span>
          <span className="font-medium">{u.subject_name ?? u.subject_id}</span>
          <CreatedAt value={u.used_at} className="ml-auto text-muted-foreground" />
        </li>
      ))}
    </ul>
  );
}

export function ProcessPanel({
  conceptId,
  onDeleted,
}: {
  conceptId: string;
  onDeleted?: (() => void) | undefined;
}) {
  const qc = useQueryClient();
  const node = useQuery({
    queryKey: ["processes", "node", conceptId],
    queryFn: () => processesApi.node(conceptId),
  });
  const docs = useQuery({
    queryKey: ["processes", "documents", conceptId],
    queryFn: () => processesApi.list({ concept_id: conceptId }),
  });
  const activeId = (docs.data ?? []).find((d) => d.is_active)?.id ?? null;
  const active = useQuery({
    queryKey: ["processes", "document", activeId],
    queryFn: () => processesApi.document(activeId!),
    enabled: !!activeId,
  });
  const [editing, setEditing] = useState(false);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["processes"] });
    void qc.invalidateQueries({ queryKey: QK.ontology() });
  };
  const ingest = useDocumentIngest({ target: { conceptId }, onStored: refresh });
  const activate = useMutation({
    mutationFn: (d: ProcessDocument) => processesApi.activate(d.id),
    onSuccess: (d) => {
      toast.success(`Version ${d.version} is now active.`);
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = async (d: ProcessDocument) => {
    try {
      await processesApi.deleteDocument(d.id);
      toast.success("Deleted.");
      refresh();
    } catch (e) {
      const status = (e as { response?: { status?: number } }).response?.status;
      if (status === 409 && window.confirm(`${errorMessage(e)}\n\nDelete it anyway?`)) {
        await processesApi.deleteDocument(d.id, true);
        toast.success("Deleted.");
        refresh();
      } else if (status !== 409) toast.error(errorMessage(e));
    }
  };

  if (node.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (!node.data) return <p className="text-sm text-red-400">{errorMessage(node.error)}</p>;
  const n = node.data;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-xs text-muted-foreground">
            {(n.path ?? []).map((p) => p.label).join(" › ")}
          </p>
          <h2 className="text-lg font-semibold">{n.label}</h2>
          {n.definition && <p className="text-sm text-muted-foreground">{n.definition}</p>}
          {!!n.synonyms?.length && (
            <p className="text-xs text-muted-foreground">
              Also matched by: {n.synonyms.join(", ")}
            </p>
          )}
        </div>
        <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
          <Pencil /> Edit
        </Button>
        <TemplateDownloadMenu conceptId={conceptId} />
      </div>
      {active.data ? (
        <DocumentSummary doc={active.data} />
      ) : (
        <p className="text-sm text-muted-foreground">No active document yet.</p>
      )}
      <FileDrop onFile={(f) => void ingest.upload(f)} busy={ingest.busy}>
        <span>Upload a new version of this process’s document</span>
      </FileDrop>
      <Button size="sm" variant="ghost" onClick={ingest.draft}>
        <Sparkles /> Draft one from a description
      </Button>
      <div>
        <p className="mb-1 text-xs font-semibold text-muted-foreground uppercase">Versions</p>
        <ul className="divide-y divide-border rounded-lg border border-border">
          {(docs.data ?? []).map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-2 px-3 py-1.5 text-sm">
              <span className="w-8 text-xs text-muted-foreground">v{d.version}</span>
              <span className="min-w-0 flex-1 truncate">{d.title || d.filename}</span>
              <DocumentStatusBadge status={d.status} active={d.is_active} />
              <CreatedAt value={d.created_at} className="text-xs text-muted-foreground" />
              {!d.is_active && d.status === "valid" && (
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  aria-label="Make active"
                  title="Make active"
                  onClick={() => activate.mutate(d)}
                >
                  <CheckCircle2 />
                </Button>
              )}
              <Button
                size="icon"
                variant="ghost"
                className="h-7 w-7"
                aria-label="Download"
                onClick={() =>
                  void downloadFrom(
                    processesApi.downloadUrl(d.id),
                    d.filename || `process-${d.id}.json`,
                  ).catch((e) => toast.error(`Download failed: ${errorMessage(e)}`))
                }
              >
                <Download />
              </Button>
              <Button
                size="icon"
                variant="ghost"
                className="h-7 w-7"
                aria-label="Delete"
                onClick={() => void remove(d)}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
          {!docs.data?.length && (
            <li className="px-3 py-3 text-sm text-muted-foreground">No documents.</li>
          )}
        </ul>
      </div>
      <div>
        <p className="mb-1 text-xs font-semibold text-muted-foreground uppercase">Built with it</p>
        <UsageList conceptId={conceptId} />
      </div>
      {ingest.dialogs}
      <NodeFormDialog
        open={editing}
        onOpenChange={setEditing}
        node={n}
        onSaved={(c) => !c && onDeleted?.()}
      />
    </div>
  );
}
