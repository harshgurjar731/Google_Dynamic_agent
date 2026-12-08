/** Lays out graph nodes automatically with dagre, keeping existing coordinates when asked. */
import dagre from "dagre";
import type { Edge, Node } from "@xyflow/react";

import type { LayoutDirection } from "./types";

export const NODE_WIDTH = 260;
export const NODE_HEIGHT = 96;

export function layoutGraph<N extends Node, E extends Edge>(
  nodes: N[],
  edges: E[],
  {
    direction = "TB",
    respectExisting = false,
  }: { direction?: LayoutDirection; respectExisting?: boolean } = {},
): N[] {
  if (!nodes.length) return nodes;
  if (
    respectExisting &&
    nodes.every((n) => n.position && (n.position.x !== 0 || n.position.y !== 0))
  )
    return nodes;
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: direction, nodesep: 48, ranksep: 64, marginx: 16, marginy: 16 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of nodes)
    g.setNode(n.id, {
      width: n.measured?.width ?? NODE_WIDTH,
      height: n.measured?.height ?? NODE_HEIGHT,
    });
  for (const e of edges)
    if (g.hasNode(e.source) && g.hasNode(e.target)) g.setEdge(e.source, e.target);
  dagre.layout(g);
  return nodes.map((n) => {
    const p = g.node(n.id) as { x: number; y: number; width: number; height: number } | undefined;
    if (!p) return n;
    return { ...n, position: { x: p.x - p.width / 2, y: p.y - p.height / 2 } };
  });
}
