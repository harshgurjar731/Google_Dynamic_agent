/**
 * Fixes a process document with AI, or drafts one from prose, then shows it for review: a line diff,
 * the model's own list of changes, the values left as TODO placeholders, and the fresh validation.
 * The result is never saved on its own; only "Accept" stores it.
 */
import { useEffect, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";

import { errorMessage } from "@/api/client";
import { processesApi, type AiFixResult } from "@/api/processes";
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

import { DiffView, prettyJson } from "./shared";
import { ReportView } from "./ValidationReportDialog";

export type AiSource =
  | {
      mode: "fix";
      documentId?: number | null;
      raw?: unknown;
      conceptId?: string | null;
      classifyAs?: string | null;
    }
  | { mode: "draft"; conceptId?: string | null; classifyAs?: string | null };

export function AiFixDialog({
  open,
  onOpenChange,
  source,
  onAccept,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  source: AiSource | null;
  onAccept: (content: unknown) => Promise<void> | void;
}) {
  const [text, setText] = useState("");
  const [result, setResult] = useState<AiFixResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);

  const run = async (prose?: string) => {
    if (!source) return;
    setBusy(true);
    setError(null);
    try {
      const r =
        source.mode === "fix"
          ? await processesApi.fix({
              document_id: source.documentId ?? null,
              raw: source.raw,
              concept_id: source.conceptId ?? null,
              classify_as: source.classifyAs ?? null,
            })
          : await processesApi.draft({
              text: prose ?? "",
              concept_id: source.conceptId ?? null,
              classify_as: source.classifyAs ?? null,
            });
      setResult(r);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  // A fix starts at once; a draft waits for the prose.
  useEffect(() => {
    if (!open) return;
    setResult(null);
    setError(null);
    setText("");
    if (source?.mode === "fix") void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, source]);

  const before = source?.mode === "fix" ? prettyJson(source.raw ?? "") : "";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-4xl overflow-auto">
        <DialogHeader>
          <DialogTitle>
            {source?.mode === "draft" ? "Draft a process document" : "Fix with AI"}
          </DialogTitle>
          <DialogDescription>
            Review the result. Nothing is saved until you accept it.
          </DialogDescription>
        </DialogHeader>
        {source?.mode === "draft" && !result && (
          <div className="space-y-2">
            <Textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={8}
              placeholder="Describe the process in your own words: who does what, the checks, the exceptions…"
            />
            <Button onClick={() => void run(text)} disabled={!text.trim() || busy}>
              {busy ? <Loader2 className="animate-spin" /> : <Sparkles />} Draft it
            </Button>
          </div>
        )}
        {busy && source?.mode === "fix" && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Fixing the document…
          </p>
        )}
        {error && <p className="text-sm text-red-400">{error}</p>}
        {result && (
          <div className="space-y-3">
            <DiffView before={before} after={prettyJson(result.document)} />
            {result.changes.length > 0 && (
              <div>
                <p className="text-xs font-semibold text-muted-foreground uppercase">
                  What changed
                </p>
                <ul className="list-disc pl-5 text-xs">
                  {result.changes.map((c, i) => (
                    <li key={i}>{c}</li>
                  ))}
                </ul>
              </div>
            )}
            {result.placeholders.length > 0 && (
              <div>
                <p className="text-xs font-semibold text-amber-300 uppercase">Left as TODO</p>
                <ul className="list-disc pl-5 font-mono text-xs">
                  {result.placeholders.map((c, i) => (
                    <li key={i}>{c}</li>
                  ))}
                </ul>
              </div>
            )}
            <ReportView report={result.report} />
          </div>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Discard
          </Button>
          <Button
            disabled={!result || saving}
            onClick={async () => {
              if (!result) return;
              setSaving(true);
              try {
                await onAccept(result.document);
                onOpenChange(false);
              } finally {
                setSaving(false);
              }
            }}
          >
            {saving && <Loader2 className="animate-spin" />} Accept
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
