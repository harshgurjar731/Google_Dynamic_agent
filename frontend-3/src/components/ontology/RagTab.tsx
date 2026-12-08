/** Every document library as a card (`LibraryTile`), sortable; each opens its own page. */
import { useMemo, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { Database, FileText, Loader2, Network } from "lucide-react";

import { ragApi } from "@/api";
import { errorMessage } from "@/api/client";
import type { LibraryCard } from "@/types";
import { cn } from "@/lib/utils";

import { docCount, libraryState } from "./libraryMeta";

const STATE_LABEL = {
  empty: "Empty",
  working: "Ingesting",
  review: "Review",
  failed: "Failed",
  graphed: "Graphed",
  untracked: "Not ingested",
} as const;
const STATE_TONE = {
  empty: "text-muted-foreground",
  working: "text-sky-300",
  review: "text-amber-300",
  failed: "text-red-300",
  graphed: "text-emerald-300",
  untracked: "text-muted-foreground",
} as const;

function LibraryTile({ lib }: { lib: LibraryCard }) {
  const state = libraryState(lib);
  return (
    <Link
      to="/ontology/libraries/$libraryId"
      params={{ libraryId: lib.id }}
      className="flex flex-col gap-2 rounded-xl border border-border bg-card/60 p-4 transition-colors hover:border-primary/50"
    >
      <div className="flex items-start gap-2">
        <Database className="mt-0.5 h-4 w-4 text-primary" />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{lib.name}</p>
          {lib.description && (
            <p className="line-clamp-2 text-xs text-muted-foreground">{lib.description}</p>
          )}
        </div>
        <span className={cn("text-[11px]", STATE_TONE[state])}>{STATE_LABEL[state]}</span>
      </div>
      <div className="mt-auto flex flex-wrap gap-3 text-xs text-muted-foreground">
        <span className="flex items-center gap-1">
          <FileText className="h-3.5 w-3.5" /> {docCount(lib)} docs · {lib.graphed} graphed
        </span>
        <span className="flex items-center gap-1">
          <Network className="h-3.5 w-3.5" /> {lib.entities} entities · {lib.relations} relations
        </span>
      </div>
      {lib.serves_domain.length > 0 && (
        <p className="truncate text-[11px] text-muted-foreground">
          Serves {lib.serves_domain.join(", ")}
        </p>
      )}
    </Link>
  );
}

const SORTS = {
  name: (a: LibraryCard, b: LibraryCard) => a.name.localeCompare(b.name),
  documents: (a: LibraryCard, b: LibraryCard) => docCount(b) - docCount(a),
  entities: (a: LibraryCard, b: LibraryCard) => b.entities - a.entities,
};

export function RagTab() {
  const overview = useQuery({ queryKey: ["rag", "overview"], queryFn: ragApi.overview });
  const [sort, setSort] = useState<keyof typeof SORTS>("name");
  const libs = useMemo(
    () => [...(overview.data?.libraries ?? [])].sort(SORTS[sort]),
    [overview.data, sort],
  );
  if (overview.isLoading)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading libraries…
      </p>
    );
  if (overview.error) return <p className="text-sm text-red-400">{errorMessage(overview.error)}</p>;
  const g = overview.data?.graph;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span>
          Knowledge graph:{" "}
          {g?.available ? (
            <span className="text-emerald-300">connected</span>
          ) : (
            <span className="text-amber-300">unavailable{g?.reason ? ` — ${g.reason}` : ""}</span>
          )}
        </span>
        <span>
          {overview.data?.totals.entities ?? 0} entities · {overview.data?.totals.relations ?? 0}{" "}
          relations
        </span>
        <select
          className="ml-auto h-8 rounded-md border border-input bg-background px-2 text-sm"
          value={sort}
          onChange={(e) => setSort(e.target.value as keyof typeof SORTS)}
          aria-label="Sort"
        >
          <option value="name">Name</option>
          <option value="documents">Documents</option>
          <option value="entities">Entities</option>
        </select>
      </div>
      {libs.length ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {libs.map((l) => (
            <LibraryTile key={l.id} lib={l} />
          ))}
        </div>
      ) : (
        <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          No document libraries yet.
        </p>
      )}
    </div>
  );
}
