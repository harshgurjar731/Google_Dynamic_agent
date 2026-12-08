/** The industry tree as an index, built once per load (kept out of the component file for fast refresh). */
import type { IndustryNode } from "@/api/industry";

export interface TreeIndex {
  byId: Map<string, IndustryNode>;
  /** Parent id (null for roots) → its child nodes. */
  children: Map<string | null, IndustryNode[]>;
  roots: IndustryNode[];
}

/** A node whose parent is unknown becomes a root. */
export function buildIndex(nodes: IndustryNode[]): TreeIndex {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const children = new Map<string | null, IndustryNode[]>();
  for (const n of nodes) {
    const parent = n.parent_id && byId.has(n.parent_id) ? n.parent_id : null;
    const list = children.get(parent) ?? [];
    list.push(n);
    children.set(parent, list);
  }
  for (const list of children.values()) list.sort((a, b) => a.label.localeCompare(b.label));
  return { byId, children, roots: children.get(null) ?? [] };
}

/** Every node above `id`, nearest first; cycles are guarded. */
export function ancestorsOf(index: TreeIndex, id: string | null | undefined): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  let cur = id ? index.byId.get(id) : undefined;
  while (cur?.parent_id && !seen.has(cur.parent_id) && index.byId.has(cur.parent_id)) {
    seen.add(cur.parent_id);
    out.push(cur.parent_id);
    cur = index.byId.get(cur.parent_id);
  }
  return out;
}
