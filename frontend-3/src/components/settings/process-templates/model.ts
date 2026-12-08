/**
 * The template map model: the classification as one tree, each node carrying the template that
 * applies to it and where that template is set. Computed from two cheap reads (the process tree and
 * the scopes with their own templates), without a request per node. Inheritance runs down the
 * tree: a node without its own template follows the nearest one above, ending at the global
 * default. Pure.
 */
import type { ProcessConcept, ProcessTemplate, ProcessTree, TemplateScope } from "@/api/processes";
import { indexTree } from "@/components/processes/ProcessCascadePicker";
import { levelOf } from "@/components/processes/ProcessTreeNav";

export type MapLevel = "global" | "industry" | "domain" | "subdomain" | "process" | "subprocess";

export interface MapNode {
  key: string;
  conceptId: string | null;
  label: string;
  level: MapLevel;
  depth: number;
  /** Set here, or null when inherited. */
  own: ProcessTemplate | null;
  /** What applies here. */
  applies: ProcessTemplate | null;
  /** The node the applying template is set on (GLOBAL_KEY for the default). */
  from: string;
  documents: number;
  children: MapNode[];
}

export const GLOBAL_KEY = "global";
export const keyOf = (conceptId: string | null | undefined) => conceptId ?? GLOBAL_KEY;

export const LEVEL_LABEL: Record<MapLevel, string> = {
  global: "Everything",
  industry: "Industry",
  domain: "Domain",
  subdomain: "Subdomain",
  process: "Process",
  subprocess: "Subprocess",
};

function levelFor(c: ProcessConcept, depth: number): MapLevel {
  const l = levelOf(c).toLowerCase();
  if (l === "process" || l === "subprocess" || l === "subdomain") return l;
  return depth === 1 ? "industry" : "domain";
}

export function buildMap(
  tree: ProcessTree | null | undefined,
  scopes: TemplateScope[] | null | undefined,
  builtin?: ProcessTemplate | null,
): MapNode {
  const index = indexTree(tree);
  const own = new Map((scopes ?? []).map((s) => [keyOf(s.concept_id), s]));
  const globalOwn = own.get(GLOBAL_KEY)?.template ?? null;
  const root: MapNode = {
    key: GLOBAL_KEY,
    conceptId: null,
    label: "Everything",
    level: "global",
    depth: 0,
    own: globalOwn,
    applies: globalOwn ?? builtin ?? null,
    from: GLOBAL_KEY,
    documents: own.get(GLOBAL_KEY)?.documents ?? 0,
    children: [],
  };
  const walk = (parent: MapNode, parentId: string | null) => {
    for (const c of index.children.get(parentId) ?? []) {
      const scope = own.get(c.id);
      const node: MapNode = {
        key: c.id,
        conceptId: c.id,
        label: c.label,
        level: levelFor(c, parent.depth + 1),
        depth: parent.depth + 1,
        own: scope?.template ?? null,
        applies: scope?.template ?? parent.applies,
        from: scope ? c.id : parent.from,
        documents: scope?.documents ?? c.documents?.total ?? 0,
        children: [],
      };
      parent.children.push(node);
      walk(node, c.id);
    }
  };
  walk(root, null);
  return root;
}

export function flatten(node: MapNode): MapNode[] {
  return [node, ...node.children.flatMap(flatten)];
}

export function find(node: MapNode, key: string): MapNode | null {
  if (node.key === key) return node;
  for (const c of node.children) {
    const hit = find(c, key);
    if (hit) return hit;
  }
  return null;
}

/** Nodes below that follow this node's own template. */
export function inheritors(node: MapNode): MapNode[] {
  return flatten(node).filter((n) => n !== node && n.from === node.key);
}

/** Keys from the root down to a node (to reveal its row). */
export function pathTo(node: MapNode, key: string, trail: string[] = []): string[] | null {
  if (node.key === key) return [...trail, node.key];
  for (const c of node.children) {
    const hit = pathTo(c, key, [...trail, node.key]);
    if (hit) return hit;
  }
  return null;
}
