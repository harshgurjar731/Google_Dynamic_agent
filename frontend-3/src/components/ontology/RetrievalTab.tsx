/** Rehearses graph-RAG retrieval for a query and scope, and syncs the knowledge tool onto agents. */
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, RefreshCw, Search } from "lucide-react";
import { toast } from "sonner";

import { ragApi } from "@/api";
import { errorMessage } from "@/api/client";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";

export function RetrievalTab() {
  const overview = useQuery({ queryKey: ["rag", "overview"], queryFn: ragApi.overview });
  const [query, setQuery] = useState("");
  const [libs, setLibs] = useState<string[]>([]);
  const [hops, setHops] = useState(2);
  const [optimize, setOptimize] = useState(true);
  const search = useMutation({
    mutationFn: () =>
      ragApi.search({
        query: query.trim(),
        ...(libs.length ? { library_ids: libs } : {}),
        hops,
        limit: 12,
        optimize,
      }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const sync = useMutation({
    mutationFn: ragApi.syncAgents,
    onSuccess: (r) =>
      toast.success(
        `Knowledge tool synced: ${String(r["attached"] ?? 0)} attached, ${String(r["detached"] ?? 0)} detached.`,
      ),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const g = search.data?.graph;
  return (
    <div className="space-y-4">
      <SectionCard
        title="Rehearse retrieval"
        description="What the knowledge tool would hand an agent for this question."
        actions={
          <Button
            size="sm"
            variant="outline"
            onClick={() => sync.mutate()}
            disabled={sync.isPending}
          >
            {sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Sync knowledge
            tool onto agents
          </Button>
        }
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (query.trim()) search.mutate();
          }}
        >
          <div className="flex gap-2">
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Which suppliers need a second approval?"
            />
            <Button type="submit" disabled={!query.trim() || search.isPending}>
              {search.isPending ? <Loader2 className="animate-spin" /> : <Search />} Search
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-sm">
            {(overview.data?.libraries ?? []).map((l) => (
              <label key={l.id} className="flex items-center gap-1.5">
                <Checkbox
                  checked={libs.includes(l.id)}
                  onCheckedChange={(c) =>
                    setLibs(c ? [...libs, l.id] : libs.filter((x) => x !== l.id))
                  }
                />
                {l.name}
              </label>
            ))}
            <label className="flex items-center gap-1.5">
              Hops
              <Input
                type="number"
                min={1}
                max={3}
                value={hops}
                onChange={(e) => setHops(Math.max(1, Math.min(3, Number(e.target.value) || 1)))}
                className="h-8 w-16"
              />
            </label>
            <label className="flex items-center gap-1.5">
              <Checkbox checked={optimize} onCheckedChange={(c) => setOptimize(!!c)} /> Optimise the
              query
            </label>
          </div>
        </form>
      </SectionCard>
      {search.data && (
        <div className="grid gap-4 lg:grid-cols-2">
          <SectionCard title={`Entities (${g?.entities.length ?? 0})`}>
            {g?.available === false && <p className="text-sm text-muted-foreground">{g.reason}</p>}
            <ul className="space-y-1 text-sm">
              {(g?.entities ?? []).map((e, i) => (
                <li key={e.id ?? i} className="flex gap-2">
                  <span className="font-medium">{e.name}</span>
                  <span className="text-xs text-muted-foreground">{e.type}</span>
                  {e.score !== undefined && (
                    <span className="ml-auto text-xs tabular-nums">
                      {Number(e.score).toFixed(2)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
            <p className="mt-3 text-xs font-semibold text-muted-foreground uppercase">
              Relations ({g?.relations.length ?? 0})
            </p>
            <ul className="space-y-1 text-xs">
              {(g?.relations ?? []).map((r, i) => (
                <li key={i}>
                  {r.source} <span className="font-mono text-primary">{r.predicate}</span>{" "}
                  {r.target}
                </li>
              ))}
            </ul>
          </SectionCard>
          <SectionCard title="Rendered for the agent">
            <pre className="max-h-[480px] overflow-auto font-mono text-[11px] whitespace-pre-wrap">
              {search.data.rendered || "(nothing found)"}
            </pre>
          </SectionCard>
        </div>
      )}
    </div>
  );
}
