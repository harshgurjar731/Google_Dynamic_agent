/**
 * The documents panel of a library: upload files (up to 50 at once), ingest a webpage, and list
 * and remove documents, singly or in bulk. The selection drops a removed document once the list
 * refreshes.
 */
import { useCallback, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  File,
  FileImage,
  FileSpreadsheet,
  FileText,
  Globe,
  Loader2,
  Trash2,
  Upload,
} from "lucide-react";
import { toast } from "sonner";

import { librariesApi } from "@/api";
import { errorMessage } from "@/api/client";
import { BulkActionBar, RowCheckbox } from "@/components/shared/BulkSelection";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import type { LibraryDocument } from "@/types";

const MAX_FILES = 50;

export function getFileIcon(doc: Pick<LibraryDocument, "name" | "mime_type" | "source_url">) {
  if (doc.source_url) return Globe;
  const mime = doc.mime_type ?? "";
  const ext = doc.name.split(".").pop()?.toLowerCase() ?? "";
  if (mime.startsWith("image/")) return FileImage;
  if (["csv", "xls", "xlsx"].includes(ext) || mime.includes("spreadsheet")) return FileSpreadsheet;
  if (
    ["pdf", "doc", "docx", "txt", "md"].includes(ext) ||
    mime.startsWith("text/") ||
    mime.includes("pdf")
  )
    return FileText;
  return File;
}

function size(n: number | undefined): string {
  if (!n) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const docId = (d: LibraryDocument) => d.id;
const docLabel = (d: LibraryDocument) => d.name;

export function DocumentsPanel({ libraryId }: { libraryId: string }) {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canWrite = allowed("POST", `/api/libraries/${libraryId}/documents`);
  const canDelete = allowed("DELETE", `/api/libraries/${libraryId}/documents/x`);
  const key = ["library-documents", libraryId];
  const docs = useQuery({ queryKey: key, queryFn: () => librariesApi.documents(libraryId) });
  const list = docs.data ?? [];
  const selection = useBulkSelection(list, docId, undefined, docLabel, canDelete);
  const bulk = useBulkDelete({
    noun: "document",
    deleteOne: (id) => librariesApi.removeDocument(libraryId, id),
    invalidate: [key, ["libraries"], ["library", libraryId]],
    selection,
  });
  const fileRef = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<{
    done: number;
    total: number;
    fraction: number;
  } | null>(null);
  const [url, setUrl] = useState("");

  const refresh = useCallback(async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["library-documents", libraryId] }),
      qc.invalidateQueries({ queryKey: ["libraries"] }),
      qc.invalidateQueries({ queryKey: ["library", libraryId] }),
    ]);
  }, [qc, libraryId]);

  const uploadDocument = async (files: FileList | null) => {
    if (!files?.length) return;
    if (files.length > MAX_FILES) {
      toast.error(`You can upload up to ${MAX_FILES} files at once.`);
      return;
    }
    const all = Array.from(files);
    let ok = 0;
    setProgress({ done: 0, total: all.length, fraction: 0 });
    for (const [i, f] of all.entries()) {
      try {
        await librariesApi.upload(libraryId, f, (fraction) =>
          setProgress({ done: i, total: all.length, fraction }),
        );
        ok += 1;
      } catch (e) {
        toast.error(`${f.name}: ${errorMessage(e)}`);
      }
      setProgress({ done: i + 1, total: all.length, fraction: 0 });
    }
    setProgress(null);
    if (fileRef.current) fileRef.current.value = "";
    if (ok) toast.success(ok === 1 ? "Document uploaded." : `${ok} documents uploaded.`);
    await refresh();
  };

  const addWebpage = useMutation({
    mutationFn: () => librariesApi.addWebpage(libraryId, url.trim()),
    onSuccess: async () => {
      toast.success("Webpage ingested.");
      setUrl("");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const removeDocument = useMutation({
    mutationFn: (id: string) => librariesApi.removeDocument(libraryId, id),
    onSuccess: async () => {
      toast.success("Document removed.");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-4">
      {canWrite && (
        <div className="grid gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-dashed border-border p-4">
            <input
              ref={fileRef}
              type="file"
              multiple
              hidden
              onChange={(e) => void uploadDocument(e.target.files)}
            />
            <Button
              variant="outline"
              disabled={!!progress}
              onClick={() => fileRef.current?.click()}
            >
              {progress ? <Loader2 className="animate-spin" /> : <Upload />} Upload files
            </Button>
            <p className="mt-2 text-xs text-muted-foreground">Up to {MAX_FILES} files at once.</p>
            {progress && (
              <div className="mt-2 space-y-1">
                <Progress value={((progress.done + progress.fraction) / progress.total) * 100} />
                <p className="text-[11px] text-muted-foreground">
                  {progress.done} / {progress.total}
                </p>
              </div>
            )}
          </div>
          <form
            className="flex items-start gap-2 rounded-lg border border-dashed border-border p-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (/^https?:\/\//.test(url.trim())) addWebpage.mutate();
            }}
          >
            <Input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://example.com/page"
            />
            <Button
              type="submit"
              variant="outline"
              disabled={!/^https?:\/\//.test(url.trim()) || addWebpage.isPending}
            >
              {addWebpage.isPending ? <Loader2 className="animate-spin" /> : <Globe />} Ingest
            </Button>
          </form>
        </div>
      )}
      <BulkActionBar
        selection={selection}
        noun="document"
        onDelete={bulk.run}
        deleting={bulk.running}
      />
      {docs.isLoading ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading documents…
        </p>
      ) : docs.error ? (
        <p className="text-sm text-red-400">{errorMessage(docs.error)}</p>
      ) : !list.length ? (
        <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          No documents yet.
        </p>
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border">
          {list.map((d) => {
            const Icon = getFileIcon(d);
            return (
              <li key={d.id} className="flex items-center gap-3 px-3 py-2">
                {selection.enabled && <RowCheckbox selection={selection} id={d.id} item={d} />}
                <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm">{d.name}</p>
                  <p className="truncate text-[11px] text-muted-foreground">
                    {d.source_url ??
                      [d.mime_type, size(d.size), d.status].filter(Boolean).join(" · ")}
                  </p>
                </div>
                <CreatedAt value={d.created_at} className="text-xs text-muted-foreground" />
                {canDelete && (
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7"
                    aria-label="Remove"
                    disabled={removeDocument.isPending}
                    onClick={() => removeDocument.mutate(d.id)}
                  >
                    <Trash2 />
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
