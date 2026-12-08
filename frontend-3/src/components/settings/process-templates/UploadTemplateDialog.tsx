/**
 * Gives a node a template in two steps: choose a file, then check what it will enforce and save. A
 * JSON Schema is used as is; an example document has a schema inferred from it, which the review
 * step explains in plain words.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Loader2, Save } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { processesApi, type TemplatePreview } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { FileDrop } from "@/components/processes/shared";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Top-level required fields, with nested required fields as "parent → child". */
export function requiredFields(schema: Record<string, unknown>, prefix = "", depth = 0): string[] {
  const req = Array.isArray(schema["required"]) ? (schema["required"] as string[]) : [];
  const props = (schema["properties"] as Record<string, Record<string, unknown>> | undefined) ?? {};
  const out: string[] = [];
  for (const k of req) {
    out.push(prefix ? `${prefix} → ${k}` : k);
    const p = props[k];
    if (p && depth < 1) {
      const inner =
        p["type"] === "array" ? ((p["items"] as Record<string, unknown> | undefined) ?? {}) : p;
      if (inner["properties"]) out.push(...requiredFields(inner, k, depth + 1));
    }
  }
  return out;
}

export function UploadTemplateDialog({
  open,
  onOpenChange,
  conceptId,
  scopeLabel,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  conceptId: string | null;
  scopeLabel: string;
}) {
  const qc = useQueryClient();
  const [preview, setPreview] = useState<TemplatePreview | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState<null | "preview" | "save">(null);

  const reset = () => {
    setPreview(null);
    setName("");
  };
  const choose = async (file: File) => {
    setBusy("preview");
    try {
      const p = await processesApi.previewTemplate(file);
      setPreview(p);
      setName(p.suggested_name);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };
  const save = async () => {
    if (!preview) return;
    setBusy("save");
    try {
      const t = await processesApi.createTemplate({
        name: name.trim(),
        schema: preview.schema,
        example: preview.example,
        kind: preview.kind,
        make_default: true,
        concept_id: conceptId,
      });
      toast.success(`${scopeLabel} now uses “${t.name}” v${t.version}.`);
      void qc.invalidateQueries({ queryKey: ["processes"] });
      void qc.invalidateQueries({ queryKey: QK.ontology() });
      reset();
      onOpenChange(false);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };
  const required = preview ? requiredFields(preview.schema) : [];

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) reset();
        onOpenChange(o);
      }}
    >
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>New template for {scopeLabel}</DialogTitle>
          <DialogDescription>
            A JSON Schema, or an example document to infer one from.
          </DialogDescription>
        </DialogHeader>
        {!preview ? (
          <FileDrop accept=".json" onFile={(f) => void choose(f)} busy={busy === "preview"}>
            <span>Drop a JSON Schema or an example document</span>
          </FileDrop>
        ) : (
          <div className="space-y-3 text-sm">
            <p>
              {preview.kind === "inferred"
                ? "This is an example document: a schema was inferred from it. Every field it has becomes expected, with the type it has there."
                : "This is a JSON Schema: it is used as it is."}
            </p>
            {required.length > 0 && (
              <div>
                <p className="text-xs text-muted-foreground">Documents filed here must have:</p>
                <ul className="ml-4 list-disc text-xs">
                  {required.slice(0, 20).map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                  {required.length > 20 && <li>…and {required.length - 20} more</li>}
                </ul>
              </div>
            )}
            {preview.problems.map((p) => (
              <p key={p} className="flex items-start gap-1.5 text-xs text-amber-300">
                <AlertTriangle className="mt-px h-3.5 w-3.5" /> {p}
              </p>
            ))}
            <div className="space-y-1">
              <Label>Name</Label>
              <Input value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <p className="text-xs text-muted-foreground">
              Saving makes it the template for {scopeLabel}; documents checked against the previous
              one are marked stale.
            </p>
          </div>
        )}
        <DialogFooter>
          {preview && (
            <Button variant="ghost" onClick={reset}>
              Choose another file
            </Button>
          )}
          <Button disabled={!preview || !name.trim() || !!busy} onClick={() => void save()}>
            {busy === "save" ? <Loader2 className="animate-spin" /> : <Save />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
