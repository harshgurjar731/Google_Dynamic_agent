/**
 * The animated illustrations on the landing page: `LiveBuild` (a simulated build that starts after
 * the hero intro; its results pop in once it has finished) and the Code, Dag, Graph, Trace,
 * Review, Workspaces and Chat visuals, plus `Reveal`. Each is a self-contained SVG or HTML mock
 * with its own timers.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Bot,
  Check,
  CircleDot,
  Database,
  FileText,
  Loader2,
  ShieldCheck,
  User,
  Wrench,
} from "lucide-react";

import { PROVIDER } from "@/lib/provider";
import { cn } from "@/lib/utils";

export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return true;
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

/** Counts 0…n on an interval; finished at once under reduced motion. */
function useTicker(n: number, every: number, start = true): number {
  const [i, setI] = useState(() => (prefersReducedMotion() ? n : 0));
  useEffect(() => {
    if (!start || prefersReducedMotion()) return;
    setI(0);
    const id = window.setInterval(() => setI((x) => (x >= n ? x : x + 1)), every);
    return () => window.clearInterval(id);
  }, [n, every, start]);
  return i;
}

function Frame({
  title,
  children,
  className,
}: {
  title: string;
  children: ReactNode;
  className?: string | undefined;
}) {
  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl border border-border bg-card/80 shadow-2xl backdrop-blur",
        className,
      )}
    >
      <div className="flex items-center gap-1.5 border-b border-border px-3 py-2">
        <span className="h-2.5 w-2.5 rounded-full bg-red-400/70" />
        <span className="h-2.5 w-2.5 rounded-full bg-amber-400/70" />
        <span className="h-2.5 w-2.5 rounded-full bg-emerald-400/70" />
        <span className="ml-2 font-mono text-[11px] text-muted-foreground">{title}</span>
      </div>
      {children}
    </div>
  );
}

const BUILD_STEPS = [
  "Reading the goal",
  "Classifying the domain",
  "Designing agents",
  "Synthesising tools",
  "Composing the workflow",
  "Dry-running test scenarios",
];

/** A simulated build. Starts when the hero intro dispatches `landing:hero-done`. */
export function LiveBuild() {
  const ref = useRef<HTMLDivElement>(null);
  const [started, setStarted] = useState(false);
  useEffect(() => {
    const root = ref.current?.closest("[data-landing]") ?? document;
    const go = () => setStarted(true);
    root.addEventListener("landing:hero-done", go);
    const fallback = window.setTimeout(go, 2600);
    return () => {
      root.removeEventListener("landing:hero-done", go);
      window.clearTimeout(fallback);
    };
  }, []);
  const i = useTicker(BUILD_STEPS.length, 900, started);
  const done = i >= BUILD_STEPS.length;
  return (
    <div ref={ref}>
      <Frame title="build · invoice-approval">
        <div className="grid gap-4 p-4 md:grid-cols-[1fr_1fr]">
          <ul className="space-y-2 text-sm">
            {BUILD_STEPS.map((s, k) => (
              <li
                key={s}
                className={cn("flex items-center gap-2 transition-opacity", k > i && "opacity-30")}
              >
                {k < i ? (
                  <Check className="h-4 w-4 text-emerald-400" />
                ) : k === i && started ? (
                  <Loader2 className="h-4 w-4 animate-spin text-primary" />
                ) : (
                  <CircleDot className="h-4 w-4 text-muted-foreground" />
                )}
                {s}
              </li>
            ))}
          </ul>
          <div className="space-y-2">
            {[
              { icon: Bot, label: "3 agents", tone: "text-emerald-300" },
              { icon: Wrench, label: "4 tools", tone: "text-cyan-300" },
              { icon: ShieldCheck, label: "6/6 scenarios passed", tone: "text-violet-300" },
            ].map((r, k) => (
              <div
                key={r.label}
                className={cn(
                  "flex items-center gap-2 rounded-lg border border-border bg-background/60 px-3 py-2 text-sm transition-all duration-500",
                  done ? "translate-y-0 opacity-100" : "translate-y-2 opacity-0",
                )}
                style={{ transitionDelay: `${k * 150}ms` }}
              >
                <r.icon className={cn("h-4 w-4", r.tone)} /> {r.label}
              </div>
            ))}
            <p
              className={cn(
                "pt-1 text-xs text-muted-foreground transition-opacity",
                done ? "opacity-100" : "opacity-0",
              )}
            >
              Traced, every step, on {PROVIDER.cloud}.
            </p>
          </div>
        </div>
      </Frame>
    </div>
  );
}

const CODE = [
  "async def check_invoice(invoice_id: str) -> dict:",
  '    """Look the invoice up and flag mismatches."""',
  "    inv = await erp.get_invoice(invoice_id)",
  "    po = await erp.get_po(inv.po_number)",
  "    return {'match': inv.total == po.total}",
];

export function CodeVisual() {
  const n = useTicker(CODE.length, 500);
  return (
    <Frame title="tools/check_invoice.py">
      <pre className="p-4 font-mono text-[12px] leading-relaxed">
        {CODE.slice(0, n).map((l, k) => (
          <div key={k}>{l || " "}</div>
        ))}
        <span className="animate-pulse">▍</span>
      </pre>
    </Frame>
  );
}

const DAG = [
  { id: "intake", x: 20, y: 60 },
  { id: "extract", x: 130, y: 20 },
  { id: "validate", x: 130, y: 100 },
  { id: "review", x: 240, y: 60 },
  { id: "post", x: 340, y: 60 },
];
const DAG_EDGES: Array<[number, number]> = [
  [0, 1],
  [0, 2],
  [1, 3],
  [2, 3],
  [3, 4],
];

export function DagVisual() {
  const n = useTicker(DAG.length, 450);
  return (
    <svg viewBox="0 0 420 150" className="w-full">
      {DAG_EDGES.map(([a, b], k) => (
        <line
          key={k}
          x1={DAG[a]!.x + 60}
          y1={DAG[a]!.y + 14}
          x2={DAG[b]!.x}
          y2={DAG[b]!.y + 14}
          className={cn(
            "stroke-primary/60 transition-opacity",
            b < n ? "opacity-100" : "opacity-0",
          )}
          strokeWidth={1.5}
        />
      ))}
      {DAG.map((d, k) => (
        <g
          key={d.id}
          className={cn("transition-opacity duration-500", k < n ? "opacity-100" : "opacity-0")}
        >
          <rect x={d.x} y={d.y} width={60} height={28} rx={6} className="fill-card stroke-border" />
          <text
            x={d.x + 30}
            y={d.y + 18}
            textAnchor="middle"
            className="fill-foreground font-mono text-[9px]"
          >
            {d.id}
          </text>
        </g>
      ))}
    </svg>
  );
}

export function GraphVisual() {
  const nodes = [
    { x: 200, y: 80, r: 18, label: "Finance" },
    { x: 90, y: 40, r: 11, label: "AP" },
    { x: 310, y: 45, r: 11, label: "Tax" },
    { x: 100, y: 130, r: 11, label: "Audit" },
    { x: 300, y: 130, r: 11, label: "Payments" },
  ];
  return (
    <svg viewBox="0 0 400 170" className="w-full">
      {nodes.slice(1).map((n, k) => (
        <line
          key={k}
          x1={200}
          y1={80}
          x2={n.x}
          y2={n.y}
          className="stroke-primary/40"
          strokeDasharray="3 3"
        />
      ))}
      {nodes.map((n) => (
        <g key={n.label}>
          <circle cx={n.x} cy={n.y} r={n.r} className="fill-primary/20 stroke-primary/60" />
          <text
            x={n.x}
            y={n.y + n.r + 12}
            textAnchor="middle"
            className="fill-muted-foreground text-[9px]"
          >
            {n.label}
          </text>
        </g>
      ))}
    </svg>
  );
}

export function TraceVisual() {
  const spans = [
    { name: "workflow invoice-approval", left: 0, width: 100, depth: 0 },
    { name: "invoke_agent extractor", left: 4, width: 38, depth: 1 },
    { name: "chat gemini", left: 6, width: 30, depth: 2 },
    { name: "execute_tool check_invoice", left: 44, width: 20, depth: 1 },
    { name: "evaluate approval-limit", left: 66, width: 6, depth: 1 },
    { name: "human_review", left: 74, width: 24, depth: 1 },
  ];
  const n = useTicker(spans.length, 350);
  return (
    <Frame title={`trace · ${PROVIDER.observability}`}>
      <div className="space-y-1 p-3">
        {spans.map((s, k) => (
          <div
            key={s.name}
            className={cn(
              "flex items-center gap-2 text-[11px] transition-opacity",
              k < n ? "opacity-100" : "opacity-0",
            )}
          >
            <span className="w-44 truncate font-mono" style={{ paddingLeft: s.depth * 10 }}>
              {s.name}
            </span>
            <div className="relative h-2 flex-1 rounded bg-muted/40">
              <div
                className="absolute h-2 rounded bg-primary/70"
                style={{ left: `${s.left}%`, width: `${s.width}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </Frame>
  );
}

export function ReviewVisual() {
  const [approved, setApproved] = useState(prefersReducedMotion());
  useEffect(() => {
    if (prefersReducedMotion()) return;
    const id = window.setInterval(() => setApproved((a) => !a), 2400);
    return () => window.clearInterval(id);
  }, []);
  return (
    <Frame title="review · invoice INV-2041">
      <div className="space-y-3 p-4 text-sm">
        <p>Total exceeds the approval limit (€12,400 &gt; €10,000).</p>
        <div className="flex gap-2">
          <span
            className={cn(
              "rounded-md border px-3 py-1 text-xs transition-colors",
              approved
                ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                : "border-border",
            )}
          >
            Approve
          </span>
          <span className="rounded-md border border-border px-3 py-1 text-xs">Reject</span>
        </div>
      </div>
    </Frame>
  );
}

export function WorkspacesVisual() {
  return (
    <div className="grid grid-cols-3 gap-2">
      {["Finance", "Operations", "Legal"].map((w) => (
        <div key={w} className="rounded-lg border border-border bg-card/70 p-3 text-xs">
          <Database className="mb-2 h-4 w-4 text-primary" />
          <p className="font-medium">{w}</p>
          <p className="text-muted-foreground">own {PROVIDER.credentialPlural}</p>
        </div>
      ))}
    </div>
  );
}

const CHAT: Array<{ who: "user" | "agent"; text: string }> = [
  { who: "user", text: "Approve every invoice under €10k that matches its PO." },
  {
    who: "agent",
    text: "Designed a 5-step workflow with a review above the limit. Want to test it?",
  },
  { who: "user", text: "Yes — run the scenarios." },
];

export function ChatVisual() {
  const n = useTicker(CHAT.length, 1200);
  return (
    <Frame title="chat">
      <div className="space-y-2 p-4">
        {CHAT.slice(0, n).map((m, k) => (
          <div
            key={k}
            className={cn("flex items-start gap-2 text-sm", m.who === "user" && "flex-row-reverse")}
          >
            {m.who === "user" ? (
              <User className="h-4 w-4 shrink-0" />
            ) : (
              <Bot className="h-4 w-4 shrink-0 text-primary" />
            )}
            <p
              className={cn(
                "rounded-lg px-3 py-1.5",
                m.who === "user" ? "bg-primary/15" : "bg-muted/50",
              )}
            >
              {m.text}
            </p>
          </div>
        ))}
        {n < CHAT.length && <FileText className="h-4 w-4 animate-pulse text-muted-foreground" />}
      </div>
    </Frame>
  );
}

/** Fades its children in when scrolled into view (no GSAP needed). */
export function Reveal({
  children,
  className,
}: {
  children: ReactNode;
  className?: string | undefined;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [shown, setShown] = useState(prefersReducedMotion());
  useEffect(() => {
    const el = ref.current;
    if (!el || shown) return;
    const io = new IntersectionObserver(([e]) => e?.isIntersecting && setShown(true), {
      threshold: 0.2,
    });
    io.observe(el);
    return () => io.disconnect();
  }, [shown]);
  return (
    <div
      ref={ref}
      className={cn(
        "transition-all duration-700",
        shown ? "translate-y-0 opacity-100" : "translate-y-4 opacity-0",
        className,
      )}
    >
      {children}
    </div>
  );
}
