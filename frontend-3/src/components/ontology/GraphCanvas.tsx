/**
 * The Catalog's general graph canvas (distinct from `components/graph/GraphCanvas`): hierarchy,
 * layered, radial and network layouts, elastic zoom, viewport controls and overlay cards.
 *
 * - The closest level above wins as a parent: a workflow prefers a subdomain to an industry.
 * - Radial dots are solid, like points on a chart; the others are rimmed.
 * - The default zoom differs by layout: network clusters are read zoomed right out, layered bands
 *   much closer.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import dagre from "dagre";
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  type SimulationNodeDatum,
} from "d3-force";
import { Maximize2, Minus, Plus } from "lucide-react";

import { cn } from "@/lib/utils";

import { TONE_VAR, type GraphTone } from "./graphTones";

export type GraphLayout = "hierarchy" | "layered" | "radial" | "network";

export interface SimpleNode {
  id: string;
  label: string;
  /** A CSS colour, or a `tone` from graphTones. */
  color?: string | undefined;
  tone?: GraphTone | undefined;
  /** Level for layering and parent choice: lower is higher up. */
  rank?: number | undefined;
  size?: number | undefined;
  sublabel?: string | undefined;
}

export interface SimpleEdge {
  id?: string | undefined;
  source: string;
  target: string;
  label?: string | undefined;
  dashed?: boolean | undefined;
}

interface Pos {
  x: number;
  y: number;
}
type Positions = Map<string, Pos>;

const rankOf = (n: SimpleNode | undefined) => n?.rank ?? 99;
const colorOf = (n: SimpleNode) => n.color ?? TONE_VAR[n.tone ?? "primary"];

/** Each node's parent: among its neighbours ranked above it, the closest level wins. */
export function parentMap(nodes: SimpleNode[], edges: SimpleEdge[]): Map<string, string> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const best = new Map<string, { id: string; rank: number }>();
  const consider = (child: string, parent: string) => {
    const c = byId.get(child);
    const p = byId.get(parent);
    if (!c || !p || rankOf(p) >= rankOf(c)) return;
    const cur = best.get(child);
    if (!cur || rankOf(p) > cur.rank || (rankOf(p) === cur.rank && parent < cur.id))
      best.set(child, { id: parent, rank: rankOf(p) });
  };
  for (const e of edges) {
    consider(e.target, e.source);
    consider(e.source, e.target);
  }
  return new Map([...best].map(([k, v]) => [k, v.id]));
}

export function boxOf(pos: Positions): { minX: number; minY: number; maxX: number; maxY: number } {
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity;
  for (const p of pos.values()) {
    minX = Math.min(minX, p.x);
    minY = Math.min(minY, p.y);
    maxX = Math.max(maxX, p.x);
    maxY = Math.max(maxY, p.y);
  }
  if (!Number.isFinite(minX)) return { minX: 0, minY: 0, maxX: 0, maxY: 0 };
  return { minX, minY, maxX, maxY };
}

export function hierarchyLayout(nodes: SimpleNode[], edges: SimpleEdge[]): Positions {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: 14, ranksep: 120 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of nodes) g.setNode(n.id, { width: 150, height: 26 });
  for (const [child, parent] of parentMap(nodes, edges)) g.setEdge(parent, child);
  dagre.layout(g);
  return new Map(nodes.map((n) => [n.id, { x: g.node(n.id).x, y: g.node(n.id).y }]));
}

export function layeredLayout(nodes: SimpleNode[]): Positions {
  const bands = new Map<number, SimpleNode[]>();
  for (const n of nodes) bands.set(rankOf(n), [...(bands.get(rankOf(n)) ?? []), n]);
  const ranks = [...bands.keys()].sort((a, b) => a - b);
  const pos: Positions = new Map();
  ranks.forEach((r, row) => {
    const list = bands.get(r)!.sort((a, b) => a.label.localeCompare(b.label));
    const perRow = 14;
    list.forEach((n, i) => {
      const sub = Math.floor(i / perRow);
      const col = i % perRow;
      const width = Math.min(list.length - sub * perRow, perRow);
      pos.set(n.id, { x: (col - (width - 1) / 2) * 120, y: row * 140 + sub * 40 });
    });
  });
  return pos;
}

/** Angular width proportional to a branch's leaves. */
export function radialLayout(nodes: SimpleNode[], edges: SimpleEdge[]): Positions {
  const parents = parentMap(nodes, edges);
  const kids = new Map<string | null, string[]>();
  for (const n of nodes) {
    const p = parents.get(n.id) ?? null;
    kids.set(p, [...(kids.get(p) ?? []), n.id]);
  }
  const leaves = new Map<string, number>();
  const count = (id: string): number => {
    const k = kids.get(id) ?? [];
    const v = k.length ? k.reduce((s, c) => s + count(c), 0) : 1;
    leaves.set(id, v);
    return v;
  };
  const roots = kids.get(null) ?? [];
  const total = roots.reduce((s, r) => s + count(r), 0) || 1;
  const pos: Positions = new Map();
  const place = (id: string, depth: number, a0: number, a1: number) => {
    const a = (a0 + a1) / 2;
    const r = depth * 150 + (depth ? 0 : roots.length > 1 ? 60 : 0);
    pos.set(id, { x: Math.cos(a) * r, y: Math.sin(a) * r });
    let cur = a0;
    for (const c of kids.get(id) ?? []) {
      const w = ((a1 - a0) * (leaves.get(c) ?? 1)) / (leaves.get(id) ?? 1);
      place(c, depth + 1, cur, cur + w);
      cur += w;
    }
  };
  let cur = 0;
  for (const r of roots) {
    const w = (Math.PI * 2 * (leaves.get(r) ?? 1)) / total;
    place(r, roots.length > 1 ? 1 : 0, cur, cur + w);
    cur += w;
  }
  return pos;
}

export function networkLayout(nodes: SimpleNode[], edges: SimpleEdge[]): Positions {
  type N = SimulationNodeDatum & { id: string };
  const sim: N[] = nodes.map((n, i) => ({ id: n.id, x: Math.cos(i) * 200, y: Math.sin(i) * 200 }));
  const ids = new Set(nodes.map((n) => n.id));
  const links = edges
    .filter((e) => ids.has(e.source) && ids.has(e.target))
    .map((e) => ({ source: e.source, target: e.target }));
  const s = forceSimulation(sim)
    .force("charge", forceManyBody().strength(-120))
    .force(
      "link",
      forceLink(links)
        .id((d) => (d as N).id)
        .distance(60),
    )
    .force("collide", forceCollide(18))
    .force("center", forceCenter(0, 0))
    .stop();
  for (let i = 0; i < 300; i++) s.tick();
  return new Map(sim.map((n) => [n.id, { x: n.x ?? 0, y: n.y ?? 0 }]));
}

const DEFAULT_ZOOM: Record<GraphLayout, number> = {
  network: 0.55,
  radial: 0.75,
  hierarchy: 0.9,
  layered: 1.15,
};

interface View {
  x: number;
  y: number;
  k: number;
}

/** Eases the view toward a target, so wheel zoom feels elastic. */
function useElasticView(initial: View) {
  const [view, setView] = useState(initial);
  const target = useRef(initial);
  const raf = useRef<number | null>(null);
  const animate = useCallback(() => {
    setView((v) => {
      const t = target.current;
      const next = {
        x: v.x + (t.x - v.x) * 0.25,
        y: v.y + (t.y - v.y) * 0.25,
        k: v.k + (t.k - v.k) * 0.25,
      };
      if (
        Math.abs(next.k - t.k) < 0.001 &&
        Math.abs(next.x - t.x) < 0.5 &&
        Math.abs(next.y - t.y) < 0.5
      ) {
        raf.current = null;
        return t;
      }
      raf.current = requestAnimationFrame(animate);
      return next;
    });
  }, []);
  const go = useCallback(
    (t: View, instant = false) => {
      target.current = t;
      if (instant) {
        if (raf.current) cancelAnimationFrame(raf.current);
        raf.current = null;
        setView(t);
      } else if (!raf.current) raf.current = requestAnimationFrame(animate);
    },
    [animate],
  );
  useEffect(() => () => void (raf.current && cancelAnimationFrame(raf.current)), []);
  return { view, go, target };
}

export function ElasticZoom({ onZoom }: { onZoom: (factor: number) => void }) {
  return (
    <div className="flex flex-col overflow-hidden rounded-md border border-border bg-background/90">
      <CanvasButton label="Zoom in" onClick={() => onZoom(1.25)}>
        <Plus className="h-3.5 w-3.5" />
      </CanvasButton>
      <CanvasButton label="Zoom out" onClick={() => onZoom(0.8)}>
        <Minus className="h-3.5 w-3.5" />
      </CanvasButton>
    </div>
  );
}

export function ViewportControls({
  onZoom,
  onFit,
}: {
  onZoom: (f: number) => void;
  onFit: () => void;
}) {
  return (
    <div className="absolute right-2 bottom-2 z-10 flex flex-col gap-1">
      <ElasticZoom onZoom={onZoom} />
      <div className="overflow-hidden rounded-md border border-border bg-background/90">
        <CanvasButton label="Fit" onClick={onFit}>
          <Maximize2 className="h-3.5 w-3.5" />
        </CanvasButton>
      </div>
    </div>
  );
}

export function CanvasButton({
  label,
  onClick,
  children,
  active,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
  active?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className={cn(
        "flex h-7 w-7 items-center justify-center hover:bg-accent",
        active && "bg-primary/15 text-primary",
      )}
    >
      {children}
    </button>
  );
}

export function CanvasCard({
  children,
  className,
}: {
  children: ReactNode;
  className?: string | undefined;
}) {
  return (
    <div
      className={cn(
        "absolute z-10 rounded-lg border border-border bg-background/95 shadow-lg backdrop-blur",
        className,
      )}
    >
      {children}
    </div>
  );
}

export function GraphCanvas({
  nodes,
  edges,
  layout = "network",
  selected,
  highlight,
  onNodeClick,
  onPaneClick,
  children,
  className,
}: {
  nodes: SimpleNode[];
  edges: SimpleEdge[];
  layout?: GraphLayout;
  selected?: string | null | undefined;
  /** When given, other nodes and edges are dimmed. */
  highlight?: Set<string> | null | undefined;
  onNodeClick?: ((n: SimpleNode) => void) | undefined;
  onPaneClick?: (() => void) | undefined;
  children?: ReactNode;
  className?: string | undefined;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 800, h: 560 });
  const pos = useMemo(() => {
    if (!nodes.length) return new Map<string, Pos>();
    if (layout === "hierarchy") return hierarchyLayout(nodes, edges);
    if (layout === "layered") return layeredLayout(nodes);
    if (layout === "radial") return radialLayout(nodes, edges);
    return networkLayout(nodes, edges);
  }, [nodes, edges, layout]);
  const { view, go, target } = useElasticView({ x: 0, y: 0, k: 1 });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(
      ([e]) => e && setSize({ w: e.contentRect.width, h: e.contentRect.height }),
    );
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const fit = useCallback(
    (instant = false) => {
      const b = boxOf(pos);
      const w = b.maxX - b.minX + 200;
      const h = b.maxY - b.minY + 120;
      const fitK = Math.min(size.w / w, size.h / h, 2);
      const k =
        layout === "layered" || layout === "hierarchy"
          ? Math.max(fitK, DEFAULT_ZOOM[layout] * 0.6)
          : Math.min(fitK, DEFAULT_ZOOM[layout]);
      go(
        {
          k,
          x: size.w / 2 - ((b.minX + b.maxX) / 2) * k,
          y: size.h / 2 - ((b.minY + b.maxY) / 2) * k,
        },
        instant,
      );
    },
    [pos, size, layout, go],
  );
  useEffect(() => fit(true), [fit]);

  const zoomAt = useCallback(
    (factor: number, cx = size.w / 2, cy = size.h / 2) => {
      const t = target.current;
      const k = Math.min(4, Math.max(0.08, t.k * factor));
      go({ k, x: cx - ((cx - t.x) * k) / t.k, y: cy - ((cy - t.y) * k) / t.k });
    },
    [go, size, target],
  );

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [zoomAt]);

  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(
    null,
  );
  const radial = layout === "radial";

  return (
    <div
      ref={ref}
      className={cn(
        "ontology-canvas relative h-full min-h-[420px] w-full touch-none overflow-hidden rounded-lg border border-border bg-background",
        className,
      )}
      onPointerDown={(e) => {
        (e.target as Element).setPointerCapture?.(e.pointerId);
        drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d) return;
        const dx = e.clientX - d.x;
        const dy = e.clientY - d.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
        if (d.moved) go({ ...target.current, x: d.vx + dx, y: d.vy + dy }, true);
      }}
      onPointerUp={(e) => {
        const d = drag.current;
        drag.current = null;
        if (d && !d.moved && (e.target as Element).tagName === "svg") onPaneClick?.();
      }}
    >
      <svg width={size.w} height={size.h} className="block">
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
          {edges.map((e, i) => {
            const a = pos.get(e.source);
            const b = pos.get(e.target);
            if (!a || !b) return null;
            const dim = highlight && !(highlight.has(e.source) && highlight.has(e.target));
            return (
              <line
                key={e.id ?? i}
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                stroke="var(--border)"
                strokeWidth={1 / Math.max(view.k, 0.4)}
                strokeDasharray={e.dashed ? "4 3" : undefined}
                opacity={dim ? 0.12 : 0.8}
              />
            );
          })}
          {nodes.map((n) => {
            const p = pos.get(n.id);
            if (!p) return null;
            const r = n.size ?? 7;
            const c = colorOf(n);
            const dim = highlight && !highlight.has(n.id);
            const isSel = selected === n.id;
            return (
              <g
                key={n.id}
                transform={`translate(${p.x},${p.y})`}
                opacity={dim ? 0.2 : 1}
                className="cursor-pointer"
                onPointerUp={(e) => {
                  if (drag.current?.moved) return;
                  e.stopPropagation();
                  drag.current = null;
                  onNodeClick?.(n);
                }}
              >
                <circle
                  r={isSel ? r + 3 : r}
                  fill={radial ? c : "var(--background)"}
                  stroke={c}
                  strokeWidth={radial ? 0 : isSel ? 3 : 2}
                />
                {(view.k > 0.45 || isSel) && (
                  <text
                    x={r + 4}
                    y={4}
                    fontSize={11 / Math.max(view.k, 0.7)}
                    className="pointer-events-none fill-foreground select-none"
                  >
                    {n.label.length > 32 ? `${n.label.slice(0, 31)}…` : n.label}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>
      <ViewportControls onZoom={(f) => zoomAt(f)} onFit={() => fit()} />
      {children}
    </div>
  );
}
