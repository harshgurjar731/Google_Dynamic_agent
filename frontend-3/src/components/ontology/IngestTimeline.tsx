/**
 * What is happening to a document while it is ingested: a vertical timeline that grows as stages
 * arrive (the Google-side index, the text fetch, N chunk extractions, the merge, the graph write).
 *
 * - Each stage arrives twice (opening, then closing with its duration), so stages are merged by id.
 * - One malformed frame costs only that frame, not the stream.
 * - Per-chunk extraction rows are collapsed into their parent, keeping only the count.
 */
import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Circle, Loader2 } from "lucide-react";

import { ragApi } from "@/api";
import { createSSEStream } from "@/api/sse";
import type { TimelineEvent } from "@/types";
import { cn } from "@/lib/utils";

const LABEL: Record<string, string> = {
  ingest: "Ingest",
  library_indexing: "Vertex AI RAG Engine is indexing the file",
  fetch_text: "Fetching the text",
  chunk: "Splitting into chunks",
  extract_chunk: "Extracting entities",
  merge: "Merging the extractions",
  commit: "Writing to the knowledge graph",
};

export type StageState = "running" | "done" | "failed";

export function stateOf(ev: Pick<TimelineEvent, "status">): StageState {
  const s = ev.status.toLowerCase();
  if (["running", "started", "pending"].includes(s)) return "running";
  if (["failed", "error"].includes(s)) return "failed";
  return "done";
}

export function detail(ev: TimelineEvent, chunks?: { done: number; total: number }): string {
  const parts: string[] = [];
  if (chunks) parts.push(`${chunks.done}/${chunks.total} chunks`);
  const m = ev.meta ?? {};
  for (const k of ["chars", "chunks", "entities", "relations", "passages"])
    if (m[k] !== undefined) parts.push(`${String(m[k])} ${k}`);
  if (ev.message) parts.push(ev.message);
  if (ev.duration_ms)
    parts.push(
      ev.duration_ms < 1000
        ? `${Math.round(ev.duration_ms)} ms`
        : `${(ev.duration_ms / 1000).toFixed(1)} s`,
    );
  return parts.join(" · ");
}

export function useIngestStream(traceId: string | null | undefined) {
  const [events, setEvents] = useState<Map<string, TimelineEvent>>(() => new Map());
  const [live, setLive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setEvents(new Map());
    setError(null);
    if (!traceId) return;
    setLive(true);
    const stop = createSSEStream(ragApi.timelineStreamUrl(traceId), {
      onEvent: (e) => {
        if (e.type === "stage") {
          try {
            const ev = JSON.parse(e.data) as TimelineEvent;
            setEvents((prev) => new Map(prev).set(String(ev.id), ev));
          } catch {
            // one malformed frame costs only that frame
          }
        } else if (e.type === "error") {
          try {
            setError((JSON.parse(e.data) as { message?: string }).message ?? e.data);
          } catch {
            setError(e.data);
          }
        } else if (e.type === "done") setLive(false);
      },
      onDone: () => setLive(false),
      onError: (err) => {
        setLive(false);
        setError(err.message);
      },
    });
    return stop;
  }, [traceId]);
  return { events: [...events.values()], live, error };
}

export function IngestTimeline({
  traceId,
  className,
}: {
  traceId: string | null | undefined;
  className?: string | undefined;
}) {
  const { events, live, error } = useIngestStream(traceId);
  const rows = useMemo(() => {
    const sorted = [...events].sort(
      (a, b) =>
        (a.seq ?? 0) - (b.seq ?? 0) || String(a.started_at).localeCompare(String(b.started_at)),
    );
    const chunkRows = sorted.filter((e) => e.stage === "extract_chunk");
    const out: Array<{ ev: TimelineEvent; chunks?: { done: number; total: number } }> = [];
    let chunkPlaced = false;
    for (const ev of sorted) {
      if (ev.stage === "ingest") continue;
      if (ev.stage === "extract_chunk") {
        if (chunkPlaced) continue;
        chunkPlaced = true;
        const total = Number(ev.meta?.["of"] ?? chunkRows.length) || chunkRows.length;
        const done = chunkRows.filter((c) => stateOf(c) === "done").length;
        const failed = chunkRows.find((c) => stateOf(c) === "failed");
        const status = failed ? "failed" : done >= total ? "done" : "running";
        out.push({
          ev: { ...ev, status, duration_ms: null, message: failed?.message ?? "" },
          chunks: { done, total },
        });
        continue;
      }
      out.push({ ev });
    }
    return out;
  }, [events]);
  if (!traceId) return null;
  return (
    <div className={cn("space-y-0", className)}>
      {rows.map(({ ev, chunks }, i) => {
        const st = stateOf(ev);
        return (
          <div key={String(ev.id)} className="relative flex gap-3 pb-3 pl-1">
            {i < rows.length - 1 && (
              <span className="absolute top-5 bottom-0 left-[11px] w-px bg-border" />
            )}
            <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-border bg-background">
              {st === "running" ? (
                <Loader2 className="h-3 w-3 animate-spin text-primary" />
              ) : st === "failed" ? (
                <AlertTriangle className="h-3 w-3 text-red-400" />
              ) : (
                <Check className="h-3 w-3 text-emerald-400" />
              )}
            </span>
            <div className="min-w-0">
              <p className="text-sm">{LABEL[ev.stage] ?? ev.stage.replace(/_/g, " ")}</p>
              <p
                className={cn(
                  "text-[11px]",
                  st === "failed" ? "text-red-300" : "text-muted-foreground",
                )}
              >
                {detail(ev, chunks)}
              </p>
            </div>
          </div>
        );
      })}
      {live && !rows.length && (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Circle className="h-3 w-3 animate-pulse" /> Waiting for the first stage…
        </p>
      )}
      {error && <p className="text-xs text-red-400">{error}</p>}
    </div>
  );
}
