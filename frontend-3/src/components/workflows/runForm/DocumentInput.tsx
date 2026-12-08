/**
 * The control for a document input (`type: "file"`). A picked file is uploaded at once into the
 * input's library and the form shows what was read; the run sends a reference, never the bytes.
 * Text can be pasted instead. A blank scan is caught before the run. Removing a document also
 * deletes it from the library (best effort).
 */
import { useRef, useState } from "react";
import { FileText, Loader2, Type, Upload, X } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { InputDocumentUpload, InputField } from "@/types";

import {
  acceptAttribute,
  acceptOf,
  acceptsFile,
  ACCEPT_GROUPS,
  isDocumentValue,
  maxFiles,
  maxSizeMb,
  type DocumentValue,
} from "./fieldModel";

export function formatSize(n: number | null | undefined): string {
  if (!n) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function DocumentCard({
  doc,
  preview,
  onRemove,
}: {
  doc: DocumentValue["$document"];
  preview?: string | undefined;
  onRemove: () => void;
}) {
  return (
    <div className="rounded-lg border border-border bg-muted/20 p-2">
      <div className="flex items-center gap-2 text-xs">
        <FileText className="h-4 w-4 text-primary" />
        <span className="min-w-0 flex-1 truncate font-medium">{doc.name}</span>
        <span className="text-muted-foreground">{formatSize(doc.size)}</span>
        <Button
          type="button"
          size="icon-xs"
          variant="ghost"
          onClick={onRemove}
          aria-label="Remove document"
        >
          <X />
        </Button>
      </div>
      {preview !== undefined && (
        <p
          className={cn(
            "mt-1 line-clamp-3 text-[11px]",
            preview.trim() ? "text-muted-foreground" : "text-amber-400",
          )}
        >
          {preview.trim()
            ? preview
            : "No text could be read from this document — is it a blank scan?"}
        </p>
      )}
    </div>
  );
}

export function DocumentInput({
  workflowName,
  field,
  value,
  onChange,
}: {
  workflowName: string;
  field: InputField;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [paste, setPaste] = useState(typeof value === "string" && value.length > 0);
  const limit = maxFiles(field);
  const docs: DocumentValue[] = Array.isArray(value)
    ? value.filter(isDocumentValue)
    : isDocumentValue(value)
      ? [value]
      : [];

  const setDocs = (next: DocumentValue[]) => onChange(limit > 1 ? next : (next[0] ?? ""));

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    const list = Array.from(files).slice(0, Math.max(0, limit - (limit > 1 ? docs.length : 0)));
    const added: DocumentValue[] = [];
    for (const f of list) {
      if (!acceptsFile(field, f.name)) {
        toast.error(
          `${f.name}: accepted types are ${acceptOf(field)
            .map((g) => ACCEPT_GROUPS[g]?.label ?? g)
            .join(", ")}`,
        );
        continue;
      }
      if (f.size > maxSizeMb(field) * 1024 * 1024) {
        toast.error(`${f.name} is larger than ${maxSizeMb(field)} MB`);
        continue;
      }
      try {
        setBusy(0);
        const r: InputDocumentUpload = await workflowsApi.uploadInputDocument(
          workflowName,
          field.name,
          f,
          (p) => setBusy(p),
        );
        added.push({
          $document: {
            library_id: r.library_id ?? "",
            document_id: r.document_id,
            name: r.filename,
            mime: r.mime_type ?? null,
            size: r.size ?? f.size,
          },
        });
        setPreviews((p) => ({ ...p, [r.document_id]: r.text_preview ?? "" }));
      } catch (e) {
        toast.error(`${f.name}: ${errorMessage(e)}`);
      }
    }
    setBusy(null);
    if (added.length) setDocs(limit > 1 ? [...docs, ...added] : added);
    if (input.current) input.current.value = "";
  };

  const remove = (d: DocumentValue) => {
    setDocs(docs.filter((x) => x.$document.document_id !== d.$document.document_id));
    void workflowsApi
      .deleteInputDocument(workflowName, field.name, d.$document.document_id)
      .catch(() => undefined);
  };

  if (paste)
    return (
      <div className="space-y-1.5">
        <Textarea
          value={typeof value === "string" ? value : ""}
          onChange={(e) => onChange(e.target.value)}
          rows={5}
          placeholder="Paste the document's text"
        />
        <Button
          type="button"
          size="xs"
          variant="ghost"
          onClick={() => (setPaste(false), onChange(limit > 1 ? [] : ""))}
        >
          <Upload /> Upload a file instead
        </Button>
      </div>
    );

  return (
    <div className="space-y-2">
      {docs.map((d) => (
        <DocumentCard
          key={d.$document.document_id}
          doc={d.$document}
          preview={previews[d.$document.document_id]}
          onRemove={() => remove(d)}
        />
      ))}
      {docs.length < limit && (
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={input}
            type="file"
            className="hidden"
            accept={acceptAttribute(field)}
            multiple={limit > 1}
            onChange={(e) => void upload(e.target.files)}
          />
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => input.current?.click()}
            disabled={busy !== null}
          >
            {busy !== null ? <Loader2 className="animate-spin" /> : <Upload />}
            {busy !== null
              ? busy < 1
                ? `Uploading ${Math.round(busy * 100)}%`
                : "Reading the document…"
              : limit > 1
                ? "Add documents"
                : "Choose a document"}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setPaste(true)}>
            <Type /> Paste text
          </Button>
          <span className="text-[11px] text-muted-foreground">
            {acceptOf(field)
              .map((g) => ACCEPT_GROUPS[g]?.label ?? g)
              .join(", ")}{" "}
            · up to {maxSizeMb(field)} MB{limit > 1 ? ` · ${limit} files` : ""}
          </span>
        </div>
      )}
    </div>
  );
}
