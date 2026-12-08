/**
 * Draws an orchestration run as its chain of layers. The backend sends the layer manifest first,
 * so the whole pipeline shows from the first frame, with the current position marked and each
 * decision's evidence attached to its layer. Overall progress is finished layers plus the running
 * one's measured part; 100% only when all have settled. The running layer opens itself only on
 * its transition into `active`, so a row the user closed is not reopened underneath them.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  BookOpenCheck,
  CheckCircle2,
  ChevronRight,
  Circle,
  CircleSlash,
  CornerUpLeft,
  Loader2,
  XCircle,
} from "lucide-react";

import { formatDuration } from "@/lib/status";
import { cn } from "@/lib/utils";

export type LayerState = "pending" | "active" | "completed" | "skipped" | "failed";

export interface LayerManifestEntry {
  name: string;
  label: string;
  detail?: string | null | undefined;
  stage?: boolean | undefined;
  hidden?: boolean | undefined;
  children?: LayerManifestEntry[] | undefined;
  concurrent?: LayerManifestEntry[] | undefined;
}

export interface SubLayer {
  id: string;
  state: LayerState;
  label?: string | undefined;
  summary?: string | undefined;
  detail?: string | undefined;
  ms?: number | undefined;
  error?: string | undefined;
}

export interface RewindNote {
  to: string;
  from: string;
  round: number;
  reason?: string | undefined;
  reset?: string[] | undefined;
}

export interface LayerRuntime {
  state: LayerState;
  ms?: number | undefined;
  summary?: string | undefined;
  error?: string | undefined;
  process?: unknown;
  runs?: number | undefined;
  startedAt?: number | undefined;
  progress?: number | null | undefined;
  detail?: string | undefined;
  done?: number | undefined;
  total?: number | undefined;
  subs?: SubLayer[] | undefined;
}

function StateIcon({ state, className }: { state: LayerState; className?: string }) {
  const cls = cn("h-4 w-4 shrink-0", className);
  if (state === "active") return <Loader2 className={cn(cls, "animate-spin text-primary")} />;
  if (state === "completed") return <CheckCircle2 className={cn(cls, "text-emerald-400")} />;
  if (state === "failed") return <XCircle className={cn(cls, "text-red-400")} />;
  if (state === "skipped") return <CircleSlash className={cn(cls, "text-muted-foreground/60")} />;
  return <Circle className={cn(cls, "text-muted-foreground/40")} />;
}

function Duration({ rt }: { rt: LayerRuntime }) {
  const [now, setNow] = useState(() => Date.now());
  const live = rt.state === "active" && rt.startedAt;
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [live]);
  const ms = live ? now - (rt.startedAt ?? now) : rt.ms;
  if (ms == null) return null;
  return (
    <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
      {formatDuration(ms)}
    </span>
  );
}

export function ProgressBar({
  value,
  className,
}: {
  value: number | null | undefined;
  className?: string;
}) {
  return (
    <div className={cn("h-1 overflow-hidden rounded-full bg-muted", className)}>
      {value == null ? (
        <div className="progress-indeterminate h-full w-1/3 rounded-full bg-primary/70" />
      ) : (
        <div
          className="h-full rounded-full bg-primary transition-[width] duration-300"
          style={{ width: `${Math.round(value * 100)}%` }}
        />
      )}
    </div>
  );
}

function LayerProgress({ rt }: { rt: LayerRuntime }) {
  if (rt.state !== "active") return null;
  return (
    <div className="mt-1.5 space-y-1">
      <ProgressBar value={rt.progress} />
      {(rt.detail || rt.total) && (
        <p className="text-[11px] text-muted-foreground">
          {rt.detail}
          {rt.total ? ` (${rt.done ?? 0}/${rt.total})` : ""}
        </p>
      )}
    </div>
  );
}

function SubLayers({ subs }: { subs: SubLayer[] }) {
  if (!subs.length) return null;
  return (
    <ul className="mt-2 space-y-1 border-l border-border pl-3">
      {subs.map((s) => (
        <li key={s.id} className="flex items-start gap-2 text-xs">
          <StateIcon state={s.state} className="mt-px h-3.5 w-3.5" />
          <div className="min-w-0 flex-1">
            <p className="truncate">{s.label ?? s.id}</p>
            {s.summary && <p className="text-muted-foreground">{s.summary}</p>}
            {s.error && <p className="text-red-400">{s.error}</p>}
          </div>
          {s.ms != null && (
            <span className="font-mono text-[10px] text-muted-foreground">
              {formatDuration(s.ms)}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

export function ProcessChip({ process }: { process: unknown }) {
  if (!process || typeof process !== "object") return null;
  const p = process as { documents?: unknown[]; names?: string[]; count?: number };
  const n = p.count ?? p.documents?.length ?? p.names?.length ?? 0;
  if (!n) return null;
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-teal-500/30 bg-teal-500/10 px-1.5 py-px text-[10px] text-teal-300">
      <BookOpenCheck className="h-3 w-3" /> process × {n}
    </span>
  );
}

export function ProcessUsePanel({ process }: { process: unknown }) {
  if (!process || typeof process !== "object") return null;
  const p = process as {
    documents?: Array<{ title?: string; name?: string; score?: number }>;
    names?: string[];
  };
  const docs: Array<{ title?: string; name?: string; score?: number }> =
    p.documents ?? (p.names ?? []).map((n) => ({ title: n }));
  if (!docs.length) return null;
  return (
    <div className="rounded-lg border border-teal-500/30 bg-teal-500/5 p-2 text-xs">
      <p className="mb-1 font-medium text-teal-300">Process knowledge used</p>
      <ul className="space-y-0.5">
        {docs.map((d, i) => (
          <li key={i} className="text-muted-foreground">
            {d.title ?? d.name}
            {typeof (d as { score?: number }).score === "number"
              ? ` · ${Math.round((d as { score: number }).score * 100)}%`
              : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Branch({ note }: { note: RewindNote }) {
  return (
    <div className="my-1 ml-2 flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-2 py-1.5 text-xs text-amber-300">
      <CornerUpLeft className="mt-px h-3.5 w-3.5 shrink-0" />
      <span>
        Round {note.round}: back to <b>{note.to}</b> from {note.from}
        {note.reason ? ` — ${note.reason}` : ""}
      </span>
    </div>
  );
}

function LayerRow({
  entry,
  rt,
  card,
  raw,
  open,
  onToggle,
  depth,
  children,
}: {
  entry: LayerManifestEntry;
  rt: LayerRuntime;
  card?: ReactNode;
  raw?: unknown;
  open: boolean;
  onToggle: () => void;
  depth: number;
  children?: ReactNode;
}) {
  const [showRaw, setShowRaw] = useState(false);
  const expandable = !!card || raw !== undefined || !!rt.subs?.length || !!rt.process || !!children;
  return (
    <li className={cn("rounded-lg", rt.state === "active" && "bg-primary/5")}>
      <button
        type="button"
        onClick={expandable ? onToggle : undefined}
        className={cn(
          "flex w-full items-start gap-2.5 rounded-lg px-2 py-1.5 text-left",
          expandable && "hover:bg-accent/40",
        )}
        style={{ paddingLeft: 8 + depth * 16 }}
        aria-expanded={expandable ? open : undefined}
      >
        <StateIcon state={rt.state} className="mt-0.5" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span
              className={cn(
                "text-sm",
                rt.state === "pending" && "text-muted-foreground",
                entry.stage && "font-semibold",
              )}
            >
              {entry.label}
            </span>
            {(rt.runs ?? 0) > 1 && (
              <span className="text-[10px] text-muted-foreground">×{rt.runs}</span>
            )}
            <ProcessChip process={rt.process} />
          </div>
          {rt.summary && rt.state !== "pending" && (
            <p className="text-xs text-muted-foreground">{rt.summary}</p>
          )}
          {rt.error && <p className="text-xs text-red-400">{rt.error}</p>}
          <LayerProgress rt={rt} />
        </div>
        <Duration rt={rt} />
        {expandable && (
          <ChevronRight
            className={cn(
              "mt-0.5 h-3.5 w-3.5 text-muted-foreground transition-transform",
              open && "rotate-90",
            )}
          />
        )}
      </button>
      {open && expandable && (
        <div className="space-y-2 pt-1 pr-2 pb-2" style={{ paddingLeft: 34 + depth * 16 }}>
          {children}
          <SubLayers subs={rt.subs ?? []} />
          <ProcessUsePanel process={rt.process} />
          {card}
          {raw !== undefined && (
            <div>
              <button
                type="button"
                onClick={() => setShowRaw((s) => !s)}
                className="text-[11px] text-muted-foreground hover:text-foreground"
              >
                {showRaw ? "Hide raw" : "Show raw"}
              </button>
              {showRaw && (
                <pre className="custom-scrollbar mt-1 max-h-72 overflow-auto rounded-md bg-muted/40 p-2 font-mono text-[11px]">
                  {JSON.stringify(raw, null, 2)}
                </pre>
              )}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function visible(entries: LayerManifestEntry[]): LayerManifestEntry[] {
  return entries.filter((e) => !e.hidden);
}

function leaves(entries: LayerManifestEntry[]): LayerManifestEntry[] {
  return entries.flatMap((e) => (e.children?.length ? leaves(e.children) : [e]));
}

export function pipelinePercent(
  manifest: LayerManifestEntry[],
  runtime: Record<string, LayerRuntime>,
): number {
  const all = leaves(visible(manifest));
  if (!all.length) return 0;
  let done = 0;
  for (const l of all) {
    const rt = runtime[l.name];
    if (!rt) continue;
    if (rt.state === "completed" || rt.state === "skipped" || rt.state === "failed") done += 1;
    else if (rt.state === "active") done += rt.progress ?? 0.1;
  }
  const settled = all.every((l) => {
    const s = runtime[l.name]?.state;
    return s === "completed" || s === "skipped" || s === "failed";
  });
  return settled ? 100 : Math.min(99, Math.round((done / all.length) * 100));
}

function stageState(
  entry: LayerManifestEntry,
  runtime: Record<string, LayerRuntime>,
): LayerRuntime {
  const own = runtime[entry.name];
  if (!entry.children?.length) return own ?? { state: "pending" };
  const kids = entry.children.map((c) => runtime[c.name]?.state ?? "pending");
  const state: LayerState = kids.some((k) => k === "failed")
    ? "failed"
    : kids.some((k) => k === "active")
      ? "active"
      : kids.every((k) => k === "completed" || k === "skipped")
        ? kids.every((k) => k === "skipped")
          ? "skipped"
          : "completed"
        : kids.some((k) => k !== "pending")
          ? "active"
          : "pending";
  return { ...(own ?? {}), state: own?.state === "failed" ? "failed" : state };
}

export function PipelineTimeline({
  manifest,
  runtime,
  cards = {},
  raw = {},
  rewinds = [],
  status,
  showProgress = true,
  className,
}: {
  manifest: LayerManifestEntry[];
  runtime: Record<string, LayerRuntime>;
  cards?: Record<string, ReactNode>;
  raw?: Record<string, unknown>;
  rewinds?: RewindNote[];
  status?: string | null | undefined;
  showProgress?: boolean;
  className?: string | undefined;
}) {
  const [open, setOpen] = useState<Set<string>>(new Set());
  const prevStates = useRef<Record<string, LayerState>>({});

  useEffect(() => {
    const opened: string[] = [];
    for (const [name, rt] of Object.entries(runtime)) {
      if (rt.state === "active" && prevStates.current[name] !== "active") opened.push(name);
      prevStates.current[name] = rt.state;
    }
    if (opened.length) setOpen((s) => new Set([...s, ...opened]));
  }, [runtime]);

  const percent = useMemo(() => pipelinePercent(manifest, runtime), [manifest, runtime]);
  const toggle = (name: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(name)) n.delete(name);
      else n.add(name);
      return n;
    });

  const render = (entries: LayerManifestEntry[], depth: number): ReactNode =>
    visible(entries).map((e) => {
      const rt = stageState(e, runtime);
      const rewindsHere = rewinds.filter((r) => r.to === e.name);
      const kids = [...(e.children ?? []), ...(e.concurrent ?? [])];
      return (
        <div key={e.name}>
          {rewindsHere.map((r) => (
            <Branch key={`${r.round}:${r.to}`} note={r} />
          ))}
          <LayerRow
            entry={e}
            rt={rt}
            card={cards[e.name]}
            raw={raw[e.name]}
            open={open.has(e.name)}
            onToggle={() => toggle(e.name)}
            depth={depth}
          >
            {kids.length > 0 && <ul className="space-y-0.5">{render(kids, 0)}</ul>}
          </LayerRow>
        </div>
      );
    });

  if (!manifest.length)
    return (
      <div className={cn("flex items-center gap-2 text-sm text-muted-foreground", className)}>
        <Loader2 className="h-4 w-4 animate-spin" /> {status ?? "Starting…"}
      </div>
    );

  return (
    <div className={cn("space-y-3", className)}>
      {showProgress && (
        <div className="space-y-1">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span className="truncate">{status ?? ""}</span>
            <span className="font-mono tabular-nums">{percent}%</span>
          </div>
          <ProgressBar value={percent / 100} />
        </div>
      )}
      <ul className="space-y-0.5">{render(manifest, 0)}</ul>
    </div>
  );
}
