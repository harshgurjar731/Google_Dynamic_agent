/** Library status helpers for the RAG views. Pure. */
import type { LibraryCard, RagDocument } from "@/types";

export const STATUS_TONE: Record<string, string> = {
  uploaded: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  indexing: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  extracting: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  scheduled: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  extracted: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  proposed: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  unsupported: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  committing: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  graphed: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  failed: "bg-red-500/15 text-red-300 border-red-500/30",
  error: "bg-red-500/15 text-red-300 border-red-500/30",
};

/** Statuses with ingestion in flight: their timeline shows unprompted. */
export const LIVE = new Set(["indexing", "extracted", "extracting", "committing"]);

/** The upload accept list. */
export const ACCEPT = ".pdf,.docx,.doc,.txt,.md,.html,.htm,.csv,.json,.pptx,.xlsx";

/** The document count comes from the document list, which also holds files never ingested here. */
export function docCount(
  lib: Pick<LibraryCard, "document_count" | "tracked">,
  docs?: RagDocument[] | null,
): number {
  if (docs) return docs.length;
  return Math.max(lib.document_count ?? 0, lib.tracked);
}

export type LibraryState = "empty" | "working" | "review" | "failed" | "graphed" | "untracked";

export function libraryState(lib: LibraryCard): LibraryState {
  if (!lib.tracked) return (lib.document_count ?? 0) > 0 ? "untracked" : "empty";
  if (lib.failed && !lib.graphed) return "failed";
  if (lib.pending) return "working";
  return "graphed";
}

export type LibraryPane = "documents" | "graph" | "ontology";
