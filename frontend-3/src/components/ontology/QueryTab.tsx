/** Runs a Cypher query against the knowledge graph and shows the result as a graph and rows. */
import { useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Loader2, Play } from "lucide-react";

import { ragApi, type CypherResult } from "@/api";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

import { GraphCanvas, type SimpleEdge, type SimpleNode } from "./GraphCanvas";
import type { GraphTone } from "./graphTones";

const TONES: GraphTone[] = [
  "domain",
  "agent",
  "tool",
  "workflow",
  "library",
  "process",
  "knowledge",
  "connector",
];

function ResultGraph({ result }: { result: CypherResult }) {
  const { nodes, edges } = useMemo(() => {
    const labels = [...new Set(result.nodes.flatMap((n) => n.labels))];
    const nodes: SimpleNode[] = result.nodes.map((n) => ({
      id: n.id,
      label: String(n.props["name"] ?? n.props["title"] ?? n.props["label"] ?? n.labels[0] ?? n.id),
      tone: TONES[labels.indexOf(n.labels[0] ?? "") % TONES.length] ?? "primary",
    }));
    const edges: SimpleEdge[] = result.edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.type,
    }));
    return { nodes, edges };
  }, [result]);
  if (!nodes.length) return null;
  return (
    <div className="h-[420px]">
      <GraphCanvas nodes={nodes} edges={edges} layout="network" />
    </div>
  );
}

const EXAMPLE = "MATCH (e:Entity)-[r]->(t:Entity)\nRETURN e, r, t\nLIMIT 50";

export function QueryTab() {
  const [query, setQuery] = useState(EXAMPLE);
  const run = useMutation({ mutationFn: () => ragApi.queryCypher(query, {}, 100) });
  const r = run.data;
  return (
    <div className="space-y-3">
      <Textarea
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        rows={5}
        className="font-mono text-xs"
        spellCheck={false}
      />
      <div className="flex items-center gap-2">
        <Button onClick={() => run.mutate()} disabled={!query.trim() || run.isPending}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Play />} Run
        </Button>
        {r && (
          <span className="text-xs text-muted-foreground">
            {r.row_count} rows{r.truncated ? " (truncated)" : ""}
            {r.execution_time_ms !== undefined ? ` · ${r.execution_time_ms} ms` : ""}
          </span>
        )}
      </div>
      {run.error && <p className="text-sm text-red-400">{errorMessage(run.error)}</p>}
      {r && (
        <>
          <ResultGraph result={r} />
          <div className="max-h-[360px] overflow-auto rounded-lg border border-border">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-muted/60 text-left">
                <tr>
                  {r.columns.map((c) => (
                    <th key={c} className="px-2 py-1.5 font-mono">
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {r.rows.map((row, i) => (
                  <tr key={i} className="border-t border-border align-top">
                    {r.columns.map((c) => (
                      <td key={c} className="max-w-xs px-2 py-1 font-mono break-all">
                        {typeof row[c] === "object" ? JSON.stringify(row[c]) : String(row[c] ?? "")}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
