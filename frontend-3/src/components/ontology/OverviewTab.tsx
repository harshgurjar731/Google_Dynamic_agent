/**
 * The Catalog overview graph: the whole platform at a glance (domains, agents, workflows, tools,
 * libraries), filterable by hierarchy and search, with a node inspector. Processes and their
 * documents appear only once the graph is narrowed, because they would roughly double the
 * unfiltered view.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Search, X } from "lucide-react";

import { ontologyApi, type OntologyGraphParams } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { OntologyGraph, OntologyGraphNode } from "@/types";
import { cn } from "@/lib/utils";

import { DomainCascadeSelect } from "./DomainCascadeSelect";
import { buildDomainTree } from "./domainTree";
import {
  CanvasCard,
  GraphCanvas,
  type GraphLayout,
  type SimpleEdge,
  type SimpleNode,
} from "./GraphCanvas";
import { KIND_META, kindColor, kindLabel } from "./graphTones";

const SUBJECT_KINDS = ["agent", "workflow", "tool", "connector", "library"];
const LAYOUTS: GraphLayout[] = ["network", "hierarchy", "layered", "radial"];

export function toSimple(graph: OntologyGraph | undefined): {
  nodes: SimpleNode[];
  edges: SimpleEdge[];
} {
  if (!graph) return { nodes: [], edges: [] };
  return {
    nodes: graph.nodes.map((n) => ({
      id: n.id,
      label: n.label,
      tone: KIND_META[n.kind]?.tone ?? "muted",
      rank: KIND_META[n.kind]?.rank ?? 5,
      size: n.kind === "industry" ? 10 : n.kind === "domain" ? 8 : 6,
    })),
    edges: graph.edges.map((e, i) => ({
      id: e.id ?? String(i),
      source: e.source,
      target: e.target,
      label: e.label ?? e.kind,
      dashed: e.kind === "broader",
    })),
  };
}

function HierarchyFilterBar({
  root,
  setRoot,
  kinds,
  setKinds,
  layout,
  setLayout,
  tree,
}: {
  root: string | null;
  setRoot: (r: string | null) => void;
  kinds: string[];
  setKinds: (k: string[]) => void;
  layout: GraphLayout;
  setLayout: (l: GraphLayout) => void;
  tree: ReturnType<typeof buildDomainTree>;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <DomainCascadeSelect tree={tree} value={root} onChange={setRoot} />
      <div className="flex flex-wrap gap-1">
        {SUBJECT_KINDS.map((k) => {
          const on = !kinds.length || kinds.includes(k);
          return (
            <button
              key={k}
              type="button"
              onClick={() =>
                setKinds(kinds.includes(k) ? kinds.filter((x) => x !== k) : [...kinds, k])
              }
              className={cn(
                "flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs",
                on ? "border-border" : "border-transparent opacity-50",
              )}
            >
              <span className="h-2 w-2 rounded-full" style={{ background: kindColor(k) }} />{" "}
              {kindLabel(k)}
            </button>
          );
        })}
      </div>
      <select
        className="ml-auto h-8 rounded-md border border-input bg-background px-2 text-sm"
        value={layout}
        onChange={(e) => setLayout(e.target.value as GraphLayout)}
        aria-label="Layout"
      >
        {LAYOUTS.map((l) => (
          <option key={l} value={l}>
            {l[0]!.toUpperCase() + l.slice(1)}
          </option>
        ))}
      </select>
    </div>
  );
}

function SearchBox({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  return (
    <form
      className="relative"
      onSubmit={(e) => {
        e.preventDefault();
        onChange(draft.trim());
      }}
    >
      <Search className="absolute top-2 left-2 h-4 w-4 text-muted-foreground" />
      <Input
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        placeholder="Search the catalog"
        className="h-8 w-64 pl-8"
      />
    </form>
  );
}

/** The node and its direct neighbours. */
export function neighbourhood(id: string, edges: SimpleEdge[]): Set<string> {
  const out = new Set([id]);
  for (const e of edges) {
    if (e.source === id) out.add(e.target);
    if (e.target === id) out.add(e.source);
  }
  return out;
}

function InspectorRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-2 text-xs">
      <span className="w-24 shrink-0 text-muted-foreground">{label}</span>
      <span className="min-w-0 break-words">{children}</span>
    </div>
  );
}

function ProcessFacts({ node }: { node: OntologyGraphNode }) {
  const docs = node["documents"] ?? node["document_count"];
  return (
    <>
      {node.level !== undefined && <InspectorRow label="Level">{node.level}</InspectorRow>}
      {docs !== undefined && <InspectorRow label="Documents">{String(docs)}</InspectorRow>}
    </>
  );
}

function DocumentFacts({ node }: { node: OntologyGraphNode }) {
  return (
    <>
      <InspectorRow label="Process">{node.concept_id}</InspectorRow>
      <InspectorRow label="Active">{node.is_active ? "yes" : "no"}</InspectorRow>
    </>
  );
}

function NodeInspector({
  node,
  graph,
  onClose,
  onFocus,
}: {
  node: OntologyGraphNode;
  graph: OntologyGraph;
  onClose: () => void;
  onFocus: (id: string) => void;
}) {
  const linked = graph.edges.filter((e) => e.source === node.id || e.target === node.id);
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  return (
    <CanvasCard className="top-2 right-2 w-80 p-3">
      <div className="mb-2 flex items-start gap-2">
        <span
          className="mt-1 h-2.5 w-2.5 shrink-0 rounded-full"
          style={{ background: kindColor(node.kind) }}
        />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{node.label}</p>
          <p className="text-[11px] text-muted-foreground">{kindLabel(node.kind)}</p>
        </div>
        <button type="button" aria-label="Close" onClick={onClose}>
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="space-y-1">
        {(node.definition || node.description) && (
          <p className="text-xs text-muted-foreground">{node.definition || node.description}</p>
        )}
        {node.purpose && <InspectorRow label="Purpose">{node.purpose}</InspectorRow>}
        {node.subject_id && <InspectorRow label="Id">{node.subject_id}</InspectorRow>}
        {(node.kind === "process" || node.kind === "subprocess") && <ProcessFacts node={node} />}
        {node.kind === "process_document" && <DocumentFacts node={node} />}
        {node.rollup_total ? (
          <InspectorRow label="Beneath">
            {Object.entries(node.rollup ?? {})
              .map(([k, v]) => `${v} ${kindLabel(k).toLowerCase()}`)
              .join(", ")}
          </InspectorRow>
        ) : null}
      </div>
      {linked.length > 0 && (
        <div className="mt-2 max-h-48 overflow-auto border-t border-border pt-2">
          {linked.slice(0, 40).map((e, i) => {
            const other = byId.get(e.source === node.id ? e.target : e.source);
            if (!other) return null;
            return (
              <button
                key={i}
                type="button"
                className="flex w-full items-center gap-1.5 rounded px-1 py-0.5 text-left text-xs hover:bg-accent"
                onClick={() => onFocus(other.id)}
              >
                <span className="font-mono text-[10px] text-muted-foreground">
                  {e.label ?? e.kind}
                </span>
                <span className="truncate">{other.label}</span>
              </button>
            );
          })}
        </div>
      )}
    </CanvasCard>
  );
}

export function OverviewTab() {
  const [root, setRoot] = useState<string | null>(null);
  const [kinds, setKinds] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [layout, setLayout] = useState<GraphLayout>("network");
  const [selected, setSelected] = useState<string | null>(null);
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts("domain"),
    queryFn: () => ontologyApi.concepts("domain"),
  });
  const tree = useMemo(() => buildDomainTree(concepts.data ?? []), [concepts.data]);
  const narrowed = !!root || !!search;
  const params: OntologyGraphParams = {
    ...(root ? { root_concept: root } : {}),
    ...(search ? { search } : {}),
    ...(kinds.length
      ? {
          kinds: [
            ...kinds,
            "industry",
            "domain",
            "subdomain",
            ...(narrowed ? ["process", "subprocess", "process_document"] : []),
          ].join(","),
        }
      : {}),
    include_processes: narrowed,
  };
  const graph = useQuery({
    queryKey: [...QK.ontologyGraph(root ?? ""), params],
    queryFn: () => ontologyApi.graph(params),
  });
  const simple = useMemo(() => toSimple(graph.data), [graph.data]);
  const highlight = useMemo(
    () => (selected ? neighbourhood(selected, simple.edges) : null),
    [selected, simple.edges],
  );
  const node = graph.data?.nodes.find((n) => n.id === selected) ?? null;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <SearchBox value={search} onChange={setSearch} />
        {(root || search || kinds.length > 0) && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setRoot(null);
              setSearch("");
              setKinds([]);
            }}
          >
            <X /> Clear filters
          </Button>
        )}
        {graph.data?.counts && (
          <span className="ml-auto text-xs text-muted-foreground">
            {Object.entries(graph.data.counts)
              .map(([k, v]) => `${v} ${kindLabel(k).toLowerCase()}`)
              .join(" · ")}
          </span>
        )}
      </div>
      <HierarchyFilterBar
        root={root}
        setRoot={setRoot}
        kinds={kinds}
        setKinds={setKinds}
        layout={layout}
        setLayout={setLayout}
        tree={tree}
      />
      <div className="h-[68vh]">
        {graph.isLoading ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Building the graph…
          </p>
        ) : graph.error ? (
          <p className="text-sm text-red-400">{errorMessage(graph.error)}</p>
        ) : (
          <GraphCanvas
            nodes={simple.nodes}
            edges={simple.edges}
            layout={layout}
            selected={selected}
            highlight={highlight}
            onNodeClick={(n) => setSelected(n.id)}
            onPaneClick={() => setSelected(null)}
          >
            {node && graph.data && (
              <NodeInspector
                node={node}
                graph={graph.data}
                onClose={() => setSelected(null)}
                onFocus={setSelected}
              />
            )}
          </GraphCanvas>
        )}
      </div>
    </div>
  );
}
