/** Index helpers for the domain concept tree. Pure. */
import type { Concept } from "@/types";

export interface DomainTreeIndex {
  byId: Map<string, Concept>;
  children: Map<string | null, Concept[]>;
  roots: Concept[];
}

export function buildDomainTree(concepts: Concept[]): DomainTreeIndex {
  const domain = concepts.filter((c) => c.scheme_id === "domain");
  const byId = new Map(domain.map((c) => [c.id, c]));
  const children = new Map<string | null, Concept[]>();
  for (const c of domain) {
    const p = c.parent_id && byId.has(c.parent_id) ? c.parent_id : null;
    children.set(p, [...(children.get(p) ?? []), c]);
  }
  for (const list of children.values()) list.sort((a, b) => a.label.localeCompare(b.label));
  return { byId, children, roots: children.get(null) ?? [] };
}

/** The concept and all its descendants. */
export function subtreeOf(tree: DomainTreeIndex, id: string): Set<string> {
  const out = new Set<string>();
  const walk = (x: string) => {
    if (out.has(x)) return;
    out.add(x);
    for (const c of tree.children.get(x) ?? []) walk(c.id);
  };
  walk(id);
  return out;
}

/** A selection includes its descendants. */
export function expandedMatchSet(tree: DomainTreeIndex, selected: Iterable<string>): Set<string> {
  const out = new Set<string>();
  for (const id of selected) for (const x of subtreeOf(tree, id)) out.add(x);
  return out;
}

export function intersects(a: Iterable<string>, b: Set<string>): boolean {
  for (const x of a) if (b.has(x)) return true;
  return false;
}

/** Root-first ancestors and the concept itself. */
export function breadcrumb(tree: DomainTreeIndex, id: string): Concept[] {
  const out: Concept[] = [];
  let cur = tree.byId.get(id);
  const seen = new Set<string>();
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id);
    out.unshift(cur);
    cur = cur.parent_id ? tree.byId.get(cur.parent_id) : undefined;
  }
  return out;
}
