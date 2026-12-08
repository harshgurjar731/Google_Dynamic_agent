/**
 * The one upload flow for process documents, used by the Processes page and both orchestration
 * pages, so every ingestion point checks, reports and offers the same fixes: upload, then server
 * validation. Valid is done. Invalid shows the report, with Fix with AI → review → accept,
 * re-upload (replacing the invalid copy), or download the template or report.
 *
 * - An invalid stored copy is replaced; a valid one gets a new version.
 * - An unfiled fix keeps its classification server-side (`replace_id`), while a new unfiled
 *   document is classified like an upload.
 */
import { useCallback, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { processesApi, type ProcessDocument } from "@/api/processes";

import { AiFixDialog, type AiSource } from "./AiFixDialog";
import { ValidationReportDialog } from "./ValidationReportDialog";

export interface IngestTarget {
  /** File under this process; otherwise unfiled (classified from the goal or `classifyAs`). */
  conceptId?: string | null | undefined;
  classifyAs?: string | null | undefined;
  goal?: string | null | undefined;
}

export function useDocumentIngest({
  target,
  onStored,
}: {
  target: IngestTarget;
  onStored?: ((doc: ProcessDocument) => void) | undefined;
}): {
  upload: (file: File) => Promise<void>;
  draft: () => void;
  busy: boolean;
  dialogs: ReactNode;
} {
  const [busy, setBusy] = useState(false);
  const [doc, setDoc] = useState<ProcessDocument | null>(null);
  const [reportOpen, setReportOpen] = useState(false);
  const [ai, setAi] = useState<AiSource | null>(null);

  const finish = useCallback(
    (d: ProcessDocument) => {
      setDoc(d);
      if (d.status === "valid" || d.report?.valid) {
        setReportOpen(false);
        toast.success(`Saved “${d.title || d.filename}” (version ${d.version}).`);
        onStored?.(d);
      } else setReportOpen(true);
    },
    [onStored],
  );

  const upload = useCallback(
    async (file: File) => {
      setBusy(true);
      try {
        const d = await processesApi.upload(file, {
          concept_id: target.conceptId ?? null,
          classify_as: target.classifyAs ?? null,
          goal: target.goal ?? null,
        });
        finish(d.report ? d : await processesApi.document(d.id));
      } catch (e) {
        toast.error(`Upload failed: ${errorMessage(e)}`);
      } finally {
        setBusy(false);
      }
    },
    [target.conceptId, target.classifyAs, target.goal, finish],
  );

  const reupload = useCallback(
    async (file: File) => {
      if (!doc) return upload(file);
      setBusy(true);
      try {
        // An invalid stored copy is replaced.
        const d = await processesApi.reupload(doc.id, file);
        finish(d.report ? d : await processesApi.document(d.id));
      } catch (e) {
        toast.error(`Upload failed: ${errorMessage(e)}`);
      } finally {
        setBusy(false);
      }
    },
    [doc, upload, finish],
  );

  const accept = useCallback(
    async (content: unknown) => {
      try {
        const conceptId = doc?.concept_id ?? target.conceptId ?? null;
        const d = conceptId
          ? await processesApi.saveJsonTo(conceptId, {
              content,
              filename: doc?.filename ?? null,
              source: "ai",
              replace_id: doc && doc.status !== "valid" ? doc.id : null,
            })
          : doc
            ? // An unfiled fix replaces the stored copy in place, so it keeps its classification server-side.
              await processesApi.reupload(
                doc.id,
                new File([JSON.stringify(content, null, 2)], doc.filename || "process.json", {
                  type: "application/json",
                }),
              )
            : await processesApi.saveJsonUnfiled({
                content,
                source: "ai",
                classify_as: target.classifyAs ?? null,
                goal: target.goal ?? null,
              });
        finish(d.report ? d : await processesApi.document(d.id));
      } catch (e) {
        toast.error(`Could not save: ${errorMessage(e)}`);
        throw e;
      }
    },
    [doc, target.conceptId, target.classifyAs, target.goal, finish],
  );

  const dialogs = (
    <>
      <ValidationReportDialog
        open={reportOpen}
        onOpenChange={setReportOpen}
        report={doc?.report ?? null}
        filename={doc?.filename ?? doc?.title}
        conceptId={doc?.concept_id ?? target.conceptId}
        onReupload={(f) => void reupload(f)}
        onFixWithAi={() => {
          setReportOpen(false);
          setAi({
            mode: "fix",
            documentId: doc?.id ?? null,
            raw: doc?.content ?? doc?.raw,
            conceptId: doc?.concept_id ?? target.conceptId ?? null,
            classifyAs: target.classifyAs ?? null,
          });
        }}
      />
      <AiFixDialog
        open={!!ai}
        onOpenChange={(o) => !o && setAi(null)}
        source={ai}
        onAccept={accept}
      />
    </>
  );

  return {
    upload,
    draft: () =>
      setAi({
        mode: "draft",
        conceptId: target.conceptId ?? null,
        classifyAs: target.classifyAs ?? null,
      }),
    busy,
    dialogs,
  };
}
