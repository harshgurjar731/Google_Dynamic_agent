/**
 * A force-laid graph of the entities and relations extracted from a library's documents
 * (committed, or a draft awaiting review), with an entity inspector.
 */
import { useMemo, useState } from "react";
import { X } from "lucide-react";

import { CanvasCard, GraphCanvas, type SimpleEdge, type SimpleNode } from "./GraphCanvas";
import type { GraphTone } from "./graphTones";

export interface EntityNode {
  id: string;
  name: string;
  type: string;
  description?: string | null | undefined;
  aliases?: string[] | undefined;
  confidence?: number | null | undefined;
}

export interface EntityEdge {
  source: string;
  target: string;
  predicate: string;
  evidence?: string | null | undefined;
  confidence?: number | null | undefined;
}

const TONES: GraphTone[] = [
  "agent",
  "domain",
  "tool",
  "workflow",
  "library",
  "process",
  "knowledge",
  "connector",
];

function EntityInspector({
  node,
  edges,
  byId,
  onClose,
  onPick,
}: {
  node: EntityNode;
  edges: EntityEdge[];
  byId: Map<string, EntityNode>;
  onClose: () => void;
  onPick: (id: string) => void;
}) {
  const linked = edges.filter((e) => e.source === node.id || e.target === node.id);
  return (
    <CanvasCard className="top-2 right-2 w-80 p-3">
      <div className="mb-1 flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{node.name}</p>
          <p className="text-[11px] text-muted-foreground">
            {node.type}
            {node.confidence != null ? ` · confidence ${node.confidence.toFixed(2)}` : ""}
          </p>
        </div>
        <button type="button" aria-label="Close" onClick={onClose}>
          <X className="h-4 w-4" />
        </button>
      </div>
      {node.description && <p className="text-xs text-muted-foreground">{node.description}</p>}
      {!!node.aliases?.length && (
        <p className="mt-1 text-[11px]">Also: {node.aliases.join(", ")}</p>
      )}
      {linked.length > 0 && (
        <div className="mt-2 max-h-56 space-y-1 overflow-auto border-t border-border pt-2">
          {linked.map((e, i) => {
            const outgoing = e.source === node.id;
            const other = byId.get(outgoing ? e.target : e.source);
            return (
              <button
                key={i}
                type="button"
                className="block w-full rounded px-1 py-0.5 text-left text-xs hover:bg-accent"
                onClick={() => other && onPick(other.id)}
              >
                {outgoing ? "→" : "←"} <span className="font-mono text-primary">{e.predicate}</span>{" "}
                {other?.name ?? (outgoing ? e.target : e.source)}
                {e.evidence && (
                  <span className="block truncate text-[10px] text-muted-foreground">
                    “{e.evidence}”
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </CanvasCard>
  );
}

export function EntityGraph({
  nodes,
  edges,
  className,
}: {
  nodes: EntityNode[];
  edges: EntityEdge[];
  className?: string | undefined;
}) {
  const [picked, setPicked] = useState<string | null>(null);
  // A relation naming an entity the list left out is still drawn, not dropped.
  const all = useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    for (const e of edges)
      for (const id of [e.source, e.target])
        if (!byId.has(id)) byId.set(id, { id, name: id.split(":").pop() ?? id, type: "unlisted" });
    return byId;
  }, [nodes, edges]);
  const { simple, simpleEdges } = useMemo(() => {
    const types = [...new Set([...all.values()].map((n) => n.type))];
    const simple: SimpleNode[] = [...all.values()].map((n) => ({
      id: n.id,
      label: n.name,
      tone:
        n.type === "unlisted"
          ? "muted"
          : (TONES[types.indexOf(n.type) % TONES.length] ?? "primary"),
    }));
    const simpleEdges: SimpleEdge[] = edges.map((e, i) => ({
      id: String(i),
      source: e.source,
      target: e.target,
      label: e.predicate,
    }));
    return { simple, simpleEdges };
  }, [all, edges]);
  const node = picked ? (all.get(picked) ?? null) : null;
  if (!simple.length)
    return (
      <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
        No entities yet.
      </p>
    );
  return (
    <div className={className ?? "h-[560px]"}>
      <GraphCanvas
        nodes={simple}
        edges={simpleEdges}
        layout="network"
        selected={picked}
        onNodeClick={(n) => setPicked(n.id)}
        onPaneClick={() => setPicked(null)}
      >
        {node && (
          <EntityInspector
            node={node}
            edges={edges}
            byId={all}
            onClose={() => setPicked(null)}
            onPick={setPicked}
          />
        )}
      </GraphCanvas>
    </div>
  );
}
