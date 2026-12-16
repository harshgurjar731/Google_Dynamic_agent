/**
 * Everything about one library on its own page: documents and their ingest status, uploads, the
 * draft review, and the knowledge graph the documents produced.
 *
 * - The document count comes from the document list, which also holds files that sit in the RAG
 *   library but were never ingested here (the overview omits them).
 * - A relation naming an entity the list left out is still drawn, not dropped (EntityGraph).
 */
import { useMemo, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  FileText,
  Loader2,
  Network,
  Play,
  RefreshCw,
  Trash2,
  Upload,
} from "lucide-react";
import { toast } from "sonner";

import { ragApi } from "@/api";
import { errorMessage } from "@/api/client";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { ExtractionDraft, RagDocument } from "@/types";
import { cn } from "@/lib/utils";

import { EntityGraph, type EntityEdge, type EntityNode } from "./EntityGraph";
import { IngestTimeline } from "./IngestTimeline";
import { ACCEPT, LIVE, STATUS_TONE, type LibraryPane } from "./libraryMeta";

/** A draft's entities and relations as graph input (entities keyed by name). */
export function draftToGraph(draft: ExtractionDraft | null | undefined): {
  nodes: EntityNode[];
  edges: EntityEdge[];
} {
  if (!draft) return { nodes: [], edges: [] };
  const nodes = draft.entities.map((e) => ({
    id: e.name,
    name: e.name,
    type: e.type,
    description: e.description ?? null,
    ...(e.aliases ? { aliases: e.aliases } : {}),
  }));
  const edges = draft.relations.map((r) => ({
    source: r.source,
    target: r.target,
    predicate: r.predicate,
    confidence: r.confidence ?? null,
  }));
  return { nodes, edges };
}

function StatusPill({ status }: { status: string }) {
  return (
    <span
      className={cn(
        "rounded-full border px-2 py-px text-[10px]",
        STATUS_TONE[status] ?? "border-border",
      )}
    >
      {status}
    </span>
  );
}

function DraftReviewModal({
  doc,
  onOpenChange,
}: {
  doc: RagDocument | null;
  onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const draft = useQuery({
    queryKey: ["rag", "draft", doc?.id],
    queryFn: () => ragApi.draft(doc!.id),
    enabled: !!doc,
  });
  const graph = useMemo(() => draftToGraph(draft.data?.draft), [draft.data]);
  const commit = useMutation({
    mutationFn: () => ragApi.commit(doc!.id),
    onSuccess: (r) => {
      const ents = Number(r["entities"] ?? graph.nodes.length);
      const rels = Number(r["relations"] ?? graph.edges.length);
      toast.success(`Committed ${ents} entities and ${rels} relations to Neo4j graph!`);
      void qc.invalidateQueries({ queryKey: ["rag"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={!!doc} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl">
        <DialogHeader>
          <DialogTitle>Review the extraction</DialogTitle>
          <DialogDescription>
            {doc?.filename} — check the entities and relations before they are written to the
            knowledge graph.
          </DialogDescription>
        </DialogHeader>
        {draft.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : draft.error ? (
          <p className="text-sm text-red-400">{errorMessage(draft.error)}</p>
        ) : (
          <div className="grid gap-3 lg:grid-cols-[1fr_300px]">
            <EntityGraph nodes={graph.nodes} edges={graph.edges} className="h-[460px]" />
            <div className="max-h-[460px] space-y-2 overflow-auto text-xs">
              <p className="font-semibold">{graph.nodes.length} entities</p>
              {graph.nodes.map((n) => (
                <p key={n.id}>
                  {n.name} <span className="text-muted-foreground">· {n.type}</span>
                </p>
              ))}
              <p className="pt-2 font-semibold">{graph.edges.length} relations</p>
              {graph.edges.map((e, i) => (
                <p key={i}>
                  {e.source} <span className="font-mono text-primary">{e.predicate}</span>{" "}
                  {e.target}
                </p>
              ))}
            </div>
          </div>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button onClick={() => commit.mutate()} disabled={!draft.data?.draft || commit.isPending}>
            {commit.isPending && <Loader2 className="animate-spin" />} Commit to the graph
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function LibraryGraphPane({ libraryId }: { libraryId: string }) {
  const g = useQuery({
    queryKey: ["rag", "graph", libraryId],
    queryFn: () => ragApi.graph({ library_id: libraryId, limit: 600 }),
  });
  const data = useMemo(
    () => ({
      nodes: (g.data?.nodes ?? []).map((n) => ({
        id: n.id,
        name: n.name ?? n.id,
        type: n.type ?? "entity",
        description: n.description ?? null,
        aliases: n.aliases ?? [],
        confidence: n.confidence ?? null,
      })),
      edges: (g.data?.edges ?? []).map((e) => ({
        source: e.source,
        target: e.target,
        predicate: e.predicate,
        evidence: e.evidence ?? null,
        confidence: e.confidence ?? null,
      })),
    }),
    [g.data],
  );
  if (g.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (g.error) return <p className="text-sm text-red-400">{errorMessage(g.error)}</p>;
  if (g.data?.available === false)
    return (
      <p className="text-sm text-muted-foreground">The knowledge graph (Neo4j) is not available.</p>
    );
  return (
    <div className="space-y-2">
      {g.data?.truncated && (
        <p className="text-xs text-muted-foreground">Showing the first 600 entities.</p>
      )}
      <EntityGraph nodes={data.nodes} edges={data.edges} />
    </div>
  );
}

export function LibraryWorkspace({ libraryId }: { libraryId: string }) {
  const qc = useQueryClient();
  const overview = useQuery({ queryKey: ["rag", "overview"], queryFn: ragApi.overview });
  const docs = useQuery({
    queryKey: ["rag", "documents", libraryId],
    queryFn: () => ragApi.documents(libraryId),
    refetchInterval: (q) =>
      q.state.data?.documents.some((d) => LIVE.has(d.status)) ? 4000 : false,
  });
  const lib = overview.data?.libraries.find((l) => l.id === libraryId);
  const [pane, setPane] = useState<LibraryPane>("documents");
  const [open, setOpen] = useState<number | null>(null);
  const [review, setReview] = useState<RagDocument | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["rag"] });

  const extract = useMutation({
    mutationFn: (d: RagDocument) => ragApi.extract(d.id),
    onSuccess: (r) => {
      toast.success("Extraction started.");
      setOpen(r.document_id as unknown as number);
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (d: RagDocument) => ragApi.deleteDocument(d.id, true),
    onSuccess: () => {
      toast.success("Document removed.");
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const uploadDocument = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    for (const f of Array.from(files)) {
      try {
        const d = await ragApi.upload(libraryId, f);
        toast.success(`Uploaded ${f.name}.`);
        setOpen(d.id);
      } catch (e) {
        toast.error(`${f.name}: ${errorMessage(e)}`);
      }
    }
    setUploading(false);
    if (fileRef.current) fileRef.current.value = "";
    refresh();
  };

  const list = docs.data?.documents ?? [];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="ghost" size="sm" asChild>
          <Link to="/ontology" search={{ tab: "rag" } as never}>
            <ArrowLeft /> Libraries
          </Link>
        </Button>
        <h1 className="text-lg font-semibold [overflow-wrap:anywhere]">{lib?.name ?? libraryId}</h1>
        <span className="text-xs text-muted-foreground">
          {list.length} documents · {lib?.entities ?? 0} entities · {lib?.relations ?? 0} relations
        </span>
        <div className="ml-auto flex gap-2">
          <input
            ref={fileRef}
            type="file"
            multiple
            hidden
            accept={ACCEPT}
            onChange={(e) => void uploadDocument(e.target.files)}
          />
          <Button size="sm" onClick={() => fileRef.current?.click()} disabled={uploading}>
            {uploading ? <Loader2 className="animate-spin" /> : <Upload />} Upload
          </Button>
          <Button size="sm" variant="outline" onClick={refresh} aria-label="Refresh">
            <RefreshCw />
          </Button>
        </div>
      </div>
      {lib?.description && <p className="text-sm text-muted-foreground">{lib.description}</p>}
      <Tabs value={pane} onValueChange={(v) => setPane(v as LibraryPane)}>
        <TabsList>
          <TabsTrigger value="documents">
            <FileText /> Documents
          </TabsTrigger>
          <TabsTrigger value="graph">
            <Network /> Knowledge graph
          </TabsTrigger>
        </TabsList>
        <TabsContent value="documents" className="mt-3">
          {docs.isLoading ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : docs.error ? (
            <p className="text-sm text-red-400">{errorMessage(docs.error)}</p>
          ) : !list.length ? (
            <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
              No documents yet. Upload one to start.
            </p>
          ) : (
            <ul className="divide-y divide-border rounded-lg border border-border">
              {list.map((d) => {
                const showTimeline = d.trace_id && (open === d.id || LIVE.has(d.status));
                const neverHere = d.status === "uploaded" && !d.trace_id;
                return (
                  <li key={d.id} className="px-3 py-2">
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        className="min-w-0 flex-1 text-left"
                        onClick={() => setOpen(open === d.id ? null : d.id)}
                      >
                        <p className="truncate text-sm">{d.filename || d.provider_doc_id}</p>
                        <p className="text-[11px] text-muted-foreground">
                          {[
                            d.mime_type,
                            d.chunk_count ? `${d.chunk_count} chunks` : null,
                            d.in_library === false ? "removed from the library" : null,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </p>
                      </button>
                      <StatusPill status={d.status} />
                      <CreatedAt value={d.created_at} className="text-xs text-muted-foreground" />
                      {d.status === "proposed" && (
                        <Button size="sm" variant="outline" onClick={() => setReview(d)}>
                          Review
                        </Button>
                      )}
                      <Button
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7"
                        aria-label="Extract"
                        title="Extract again"
                        disabled={LIVE.has(d.status)}
                        onClick={() => extract.mutate(d)}
                      >
                        <Play />
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7"
                        aria-label="Delete"
                        onClick={() => {
                          if (window.confirm(`Delete ${d.filename} and its graph?`))
                            remove.mutate(d);
                        }}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                    {neverHere && open === d.id && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        In the RAG library, but never indexed or extracted here. Run an extraction
                        to add it to the knowledge graph.
                      </p>
                    )}
                    {d.error && <p className="mt-1 text-xs text-red-300">{d.error}</p>}
                    {showTimeline && <IngestTimeline traceId={d.trace_id} className="mt-2 ml-2" />}
                  </li>
                );
              })}
            </ul>
          )}
        </TabsContent>
        <TabsContent value="graph" className="mt-3">
          {pane === "graph" && <LibraryGraphPane libraryId={libraryId} />}
        </TabsContent>
      </Tabs>
      <DraftReviewModal doc={review} onOpenChange={(o) => !o && setReview(null)} />
    </div>
  );
}

export { LibraryWorkspace as LibraryDetail };
