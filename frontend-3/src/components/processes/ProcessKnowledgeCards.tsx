/**
 * Timeline evidence for process knowledge on both orchestration pages: what was used (uploaded, or
 * matched from the inventory) or why nothing was, with the scored candidates; and every element
 * used, per layer. The per-layer list is what makes a with/without comparison readable.
 */
import { FileText } from "lucide-react";

import { ProcessUseList, RefChip } from "./shared";

/** The `process_knowledge` event (app/process/context.py `to_event`). */
export interface ProcessKnowledgeEvent {
  enabled: boolean;
  mode: string;
  message?: string;
  scope_label?: string;
  documents: Array<{
    id: number;
    title?: string;
    version?: number;
    concept_id?: string;
    label?: string;
  }>;
  candidates: Array<{
    concept_id: string;
    label: string;
    score: number;
    document_id?: number | null;
  }>;
  summary?: string;
  counts?: Record<string, number>;
}

/** The `process_knowledge_applied` event. */
export interface ProcessAppliedEvent {
  usage: Record<
    string,
    Array<{ ref?: string | null; how?: string | null; target?: string | null }>
  >;
  subject?: string;
  documents?: ProcessKnowledgeEvent["documents"];
}

const MODE_TEXT: Record<string, string> = {
  uploaded: "Attached to this request",
  attached: "Attached to this request",
  matched: "Matched from the inventory",
  none: "No process knowledge used",
};

export function ProcessKnowledgeCard({ data }: { data: unknown }) {
  const d = data as ProcessKnowledgeEvent;
  if (!d) return null;
  return (
    <div className="space-y-2 text-xs">
      <p className="font-medium">
        {d.enabled ? (MODE_TEXT[d.mode] ?? d.mode) : "Process knowledge is off for this build"}
      </p>
      {d.scope_label && <p className="text-muted-foreground">Scope: {d.scope_label}</p>}
      {d.documents.map((doc) => (
        <p key={doc.id} className="flex items-center gap-1.5">
          <FileText className="h-3.5 w-3.5 text-primary" /> {doc.title ?? doc.label}{" "}
          {doc.version ? <span className="text-muted-foreground">v{doc.version}</span> : null}
        </p>
      ))}
      {(d.summary || d.message) && (
        <p className="text-muted-foreground">{d.summary || d.message}</p>
      )}
      {d.counts && Object.values(d.counts).some(Boolean) && (
        <p className="text-muted-foreground">
          {Object.entries(d.counts)
            .filter(([, v]) => v)
            .map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`)
            .join(" · ")}
        </p>
      )}
      {d.candidates.length > 0 && (
        <div>
          <p className="text-[10px] font-semibold text-muted-foreground uppercase">Candidates</p>
          <ul className="space-y-0.5">
            {d.candidates.map((c) => (
              <li key={c.concept_id} className="flex items-center gap-2">
                <span className="truncate">{c.label}</span>
                {!c.document_id && (
                  <span className="text-[10px] text-muted-foreground">(no document)</span>
                )}
                <span className="ml-auto tabular-nums">{c.score.toFixed(2)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function ProcessAppliedCard({ data }: { data: unknown }) {
  const d = data as ProcessAppliedEvent;
  const layers = Object.entries(d?.usage ?? {}).filter(([, v]) => v.length);
  if (!layers.length)
    return <p className="text-xs text-muted-foreground">No process element was used.</p>;
  return (
    <div className="space-y-2 text-xs">
      {d.subject && <p className="text-muted-foreground">For {d.subject}</p>}
      {layers.map(([layer, items]) => (
        <div key={layer}>
          <p className="mb-0.5">
            <RefChip>{layer}</RefChip>{" "}
            <span className="text-muted-foreground">{items.length} used</span>
          </p>
          <ProcessUseList items={items} />
        </div>
      ))}
    </div>
  );
}
