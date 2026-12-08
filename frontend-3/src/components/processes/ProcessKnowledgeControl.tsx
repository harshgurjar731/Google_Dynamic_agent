/**
 * The process-knowledge bar on the agent and workflow orchestration pages: a toggle (to build with
 * and without, and compare), the documents attached to this request, and, when none are attached, a
 * live preview of the process the layer would match from the inventory.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, FileText, FolderInput, Loader2, Paperclip, X } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { processesApi, type ProcessDocument, type ProcessKnowledgeRequest } from "@/api/processes";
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
import { Switch } from "@/components/ui/switch";

import { ProcessCascadePicker, indexTree } from "./ProcessCascadePicker";
import { DocumentStatusBadge, FileDrop, TemplateLine } from "./shared";
import { useDocumentIngest } from "./useDocumentIngest";

const STORAGE_KEY = "process-knowledge-enabled";
const GUIDANCE_KEY = "process-guidance-mode";

export interface AttachedDoc {
  id: number;
  title: string;
  version?: number | undefined;
  conceptId?: string | null | undefined;
  status?: string | undefined;
}

export interface ProcessKnowledgeState {
  enabled: boolean;
  documents: AttachedDoc[];
  guidance: "auto" | "off";
}

function readStored<T extends string>(key: string, fallback: T): T {
  try {
    return (window.localStorage.getItem(key) as T | null) ?? fallback;
  } catch {
    // Without storage, the choice lasts only for this visit.
    return fallback;
  }
}

function writeStored(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* storage unavailable: the choice lasts only for this visit */
  }
}

/** The toggle (remembered), the attached documents and the guidance mode, plus the request they make. */
export function useProcessKnowledge(defaultEnabled = true) {
  const [state, setState] = useState<ProcessKnowledgeState>(() => ({
    enabled: readStored(STORAGE_KEY, defaultEnabled ? "1" : "0") === "1",
    documents: [],
    guidance: readStored<"auto" | "off">(GUIDANCE_KEY, "auto"),
  }));
  const setEnabled = useCallback((enabled: boolean) => {
    writeStored(STORAGE_KEY, enabled ? "1" : "0");
    setState((s) => ({ ...s, enabled }));
  }, []);
  const setGuidance = useCallback((guidance: "auto" | "off") => {
    writeStored(GUIDANCE_KEY, guidance);
    setState((s) => ({ ...s, guidance }));
  }, []);
  const attach = useCallback(
    (doc: AttachedDoc) =>
      setState((s) => ({ ...s, documents: [...s.documents.filter((d) => d.id !== doc.id), doc] })),
    [],
  );
  const replace = useCallback(
    (doc: AttachedDoc) =>
      setState((s) => ({ ...s, documents: s.documents.map((d) => (d.id === doc.id ? doc : d)) })),
    [],
  );
  const detach = useCallback(
    (id: number) => setState((s) => ({ ...s, documents: s.documents.filter((d) => d.id !== id) })),
    [],
  );
  const clear = useCallback(() => setState((s) => ({ ...s, documents: [] })), []);
  const request = useMemo<ProcessKnowledgeRequest>(
    () => ({
      enabled: state.enabled,
      document_ids: state.documents.map((d) => d.id),
      guidance: { mode: state.guidance },
    }),
    [state],
  );
  return { state, setEnabled, setGuidance, attach, replace, detach, clear, request };
}

export type ProcessKnowledge = ReturnType<typeof useProcessKnowledge>;

const toAttached = (d: ProcessDocument): AttachedDoc => ({
  id: d.id,
  title: d.title || d.filename || `Document ${d.id}`,
  version: d.version,
  conceptId: d.concept_id,
  status: d.status,
});

/** Attach an inventory document (by process) or upload one for this request only. */
function AttachDialog({
  open,
  onOpenChange,
  goal,
  onAttach,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  goal: string;
  onAttach: (d: AttachedDoc) => void;
}) {
  const tree = useQuery({
    queryKey: ["processes", "tree"],
    queryFn: processesApi.tree,
    enabled: open,
  });
  const index = useMemo(() => indexTree(tree.data), [tree.data]);
  const [conceptId, setConceptId] = useState<string | null>(null);
  const docs = useQuery({
    queryKey: ["processes", "documents", conceptId],
    queryFn: () => processesApi.list({ concept_id: conceptId! }),
    enabled: open && !!conceptId,
  });
  const template = useQuery({
    queryKey: ["processes", "template-for", conceptId],
    queryFn: () => processesApi.templateFor(conceptId!),
    enabled: open && !!conceptId,
    retry: false,
  });
  const ingest = useDocumentIngest({
    target: { conceptId, goal },
    onStored: (d) => {
      onAttach(toAttached(d));
      onOpenChange(false);
    },
  });
  const active = (docs.data ?? []).find((d) => d.is_active) ?? null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Attach process knowledge</DialogTitle>
          <DialogDescription>
            Pick a process from the inventory, or upload a document for this request.
          </DialogDescription>
        </DialogHeader>
        {tree.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : (
          <ProcessCascadePicker
            index={index}
            value={conceptId}
            onChange={setConceptId}
            processesOnly
          />
        )}
        {conceptId && (
          <div className="space-y-1 rounded-md border border-border p-2 text-sm">
            <TemplateLine
              template={
                template.data
                  ? {
                      name: template.data.name,
                      version: template.data.version ?? null,
                      inherited: template.data.inherited,
                    }
                  : null
              }
            />
            {active ? (
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-primary" />
                <span className="flex-1 truncate">{active.title || active.filename}</span>
                <DocumentStatusBadge status={active.status} active />
                <Button
                  size="sm"
                  onClick={() => {
                    onAttach(toAttached(active));
                    onOpenChange(false);
                  }}
                >
                  Attach
                </Button>
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">This process has no active document.</p>
            )}
          </div>
        )}
        <FileDrop onFile={(f) => void ingest.upload(f)} busy={ingest.busy}>
          <span>
            {conceptId
              ? "Or upload a new version for this process"
              : "Or upload a document (it is stored unfiled until you file it)"}
          </span>
        </FileDrop>
        <DialogFooter>
          <Button variant="ghost" onClick={ingest.draft}>
            Draft from a description
          </Button>
        </DialogFooter>
        {ingest.dialogs}
      </DialogContent>
    </Dialog>
  );
}

/** File an attached unfiled document under a process of the inventory. */
function FileUnderDialog({
  doc,
  onOpenChange,
  onFiled,
}: {
  doc: AttachedDoc | null;
  onOpenChange: (o: boolean) => void;
  onFiled: (d: AttachedDoc) => void;
}) {
  const qc = useQueryClient();
  const tree = useQuery({
    queryKey: ["processes", "tree"],
    queryFn: processesApi.tree,
    enabled: !!doc,
  });
  const index = useMemo(() => indexTree(tree.data), [tree.data]);
  const [conceptId, setConceptId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const file = async () => {
    if (!doc || !conceptId) return;
    setBusy(true);
    try {
      const d = await processesApi.fileUnder(doc.id, conceptId);
      if (d.status === "valid") toast.success(`Saved to Processes as version ${d.version}.`);
      else
        toast.warning(
          `Filed, but it does not fit this process (${d.error_count} problem${d.error_count === 1 ? "" : "s"}). Fix it on the Processes page.`,
        );
      void qc.invalidateQueries({ queryKey: ["processes"] });
      void qc.invalidateQueries({ queryKey: QK.ontology() });
      onFiled(toAttached(d));
      onOpenChange(false);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={!!doc} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Save to Processes</DialogTitle>
          <DialogDescription>
            File “{doc?.title}” under a process so later builds can match it.
          </DialogDescription>
        </DialogHeader>
        <ProcessCascadePicker
          index={index}
          value={conceptId}
          onChange={setConceptId}
          processesOnly
        />
        <DialogFooter>
          <Button disabled={!conceptId || busy} onClick={() => void file()}>
            {busy && <Loader2 className="animate-spin" />} File it
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Whether reviewed guidance from the Knowledge page is applied to the build. */
function GuidanceToggle({
  value,
  onChange,
}: {
  value: "auto" | "off";
  onChange: (v: "auto" | "off") => void;
}) {
  const counts = useQuery({
    queryKey: ["knowledge", "counts"],
    queryFn: knowledgeApi.counts,
    staleTime: 60_000,
  });
  const active = counts.data?.counts?.["guidance"]?.["active"] ?? 0;
  if (!active) return null;
  return (
    <label
      className="flex items-center gap-1.5 text-xs text-muted-foreground"
      title="Reviewed guidance from the Knowledge page"
    >
      <BookOpen className="h-3.5 w-3.5" />
      Guidance ({active})
      <Switch checked={value === "auto"} onCheckedChange={(c) => onChange(c ? "auto" : "off")} />
    </label>
  );
}

export function ProcessKnowledgeControl({
  knowledge,
  goal = "",
}: {
  knowledge: ProcessKnowledge;
  goal?: string | undefined;
}) {
  const config = useQuery({
    queryKey: ["processes", "config"],
    queryFn: processesApi.config,
    staleTime: 60_000,
  });
  const [attaching, setAttaching] = useState(false);
  const [filing, setFiling] = useState<AttachedDoc | null>(null);
  const [debounced, setDebounced] = useState(goal.trim());
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(goal.trim()), 500);
    return () => window.clearTimeout(t);
  }, [goal]);
  const { state } = knowledge;
  const preview = useQuery({
    queryKey: ["processes", "resolve", debounced],
    queryFn: () => processesApi.resolve(debounced),
    enabled: state.enabled && !state.documents.length && debounced.length >= 8,
    staleTime: 30_000,
  });
  const best = preview.data?.documents?.[0] ?? null;
  const top = preview.data?.candidates?.[0] ?? null;

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-card/50 px-3 py-2 text-sm">
      <label className="flex items-center gap-2 font-medium">
        <Switch checked={state.enabled} onCheckedChange={knowledge.setEnabled} />
        Process knowledge
      </label>
      {!state.enabled ? (
        <span className="text-xs text-muted-foreground">
          Off: built from the request alone (useful to compare).
        </span>
      ) : (
        <>
          {state.documents.map((d) => (
            <span
              key={d.id}
              className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-2 py-0.5 text-xs"
            >
              <FileText className="h-3 w-3" /> {d.title}
              {d.version ? <span className="text-muted-foreground">v{d.version}</span> : null}
              {!d.conceptId && (
                <button
                  type="button"
                  className="ml-1 text-primary"
                  title="Save to Processes"
                  onClick={() => setFiling(d)}
                >
                  <FolderInput className="h-3 w-3" />
                </button>
              )}
              <button type="button" aria-label="Detach" onClick={() => knowledge.detach(d.id)}>
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
          {!state.documents.length && (
            <span className="text-xs text-muted-foreground">
              {preview.isFetching ? (
                <Loader2 className="inline h-3 w-3 animate-spin" />
              ) : best ? (
                <>
                  Would use <span className="font-medium text-foreground">{best.title}</span>
                  {top ? ` (${top.label}, ${top.score.toFixed(2)})` : ""}
                </>
              ) : debounced.length >= 8 ? (
                (preview.data?.message ?? "No process in the inventory matches this request yet.")
              ) : (
                "Matched from the inventory when you describe the request."
              )}
            </span>
          )}
          <Button size="sm" variant="ghost" className="h-7" onClick={() => setAttaching(true)}>
            <Paperclip /> Attach
          </Button>
          <span className="ml-auto" />
          <GuidanceToggle value={state.guidance} onChange={knowledge.setGuidance} />
          {config.data?.template?.name && (
            <span className="text-[10px] text-muted-foreground">
              Template: {config.data.template.name}
            </span>
          )}
        </>
      )}
      <AttachDialog
        open={attaching}
        onOpenChange={setAttaching}
        goal={goal}
        onAttach={knowledge.attach}
      />
      <FileUnderDialog
        doc={filing}
        onOpenChange={(o) => !o && setFiling(null)}
        onFiled={knowledge.replace}
      />
    </div>
  );
}
