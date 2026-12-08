/**
 * Renders one trace as a span tree, with each span's details (attributes, logs, request body,
 * errors), rule verdicts and a link to open it in the Google Cloud console.
 */
import { useMemo, useState, type ReactNode } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, ExternalLink } from "lucide-react";

import type { RuleVerdictRow, SpanRow, TraceDetail } from "@/api/observability";
import { Button } from "@/components/ui/button";
import { PROVIDER } from "@/lib/provider";
import { cn } from "@/lib/utils";

import {
  KindPill,
  VerdictPill,
  formatDuration,
  formatTokens,
  isErrorSpan,
  nsToDate,
  pretty,
} from "./logMeta";

export interface SpanNode {
  span: SpanRow;
  children: SpanNode[];
  depth: number;
}

export function buildTree(spans: SpanRow[]): SpanNode[] {
  const ids = new Set(spans.map((s) => s.span_id));
  const byParent = new Map<string, SpanRow[]>();
  const roots: SpanRow[] = [];
  for (const s of spans) {
    const p = s.parent_span_id;
    if (!p || !ids.has(p)) roots.push(s);
    else byParent.set(p, [...(byParent.get(p) ?? []), s]);
  }
  const make = (s: SpanRow, depth: number): SpanNode => ({
    span: s,
    depth,
    children: (byParent.get(s.span_id) ?? [])
      .sort((a, b) => (a.start_time_ns ?? 0) - (b.start_time_ns ?? 0))
      .map((c) => make(c, depth + 1)),
  });
  return roots
    .sort((a, b) => (a.start_time_ns ?? 0) - (b.start_time_ns ?? 0))
    .map((r) => make(r, 0));
}

export function flatten(nodes: SpanNode[], collapsed: Set<string>): SpanNode[] {
  const out: SpanNode[] = [];
  const walk = (n: SpanNode) => {
    out.push(n);
    if (!collapsed.has(n.span.span_id)) n.children.forEach(walk);
  };
  nodes.forEach(walk);
  return out;
}

export function OpenInConsole({
  url,
  size = "sm",
}: {
  url: string | null | undefined;
  size?: "sm" | "default";
}) {
  if (!url) return null;
  return (
    <Button variant="outline" size={size} asChild>
      <a href={url} target="_blank" rel="noreferrer">
        <ExternalLink /> Open in {PROVIDER.observability}
      </a>
    </Button>
  );
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <p className="text-[10px] font-semibold tracking-wide text-muted-foreground uppercase">
        {title}
      </p>
      {children}
    </div>
  );
}

function Pre({ children, className }: { children: string; className?: string | undefined }) {
  return (
    <pre
      className={cn(
        "max-h-72 overflow-auto rounded-md border border-border bg-muted/30 p-2 font-mono text-[11px] whitespace-pre-wrap",
        className,
      )}
    >
      {children}
    </pre>
  );
}

const HIDDEN = new Set(["app.request.body", "exception.stacktrace"]);

export function SpanDetail({ span }: { span: SpanRow }) {
  const a = span.attributes ?? {};
  const body = a["app.request.body"];
  const error = a["exception.message"] ?? a["error.message"] ?? a["error.type"];
  const stack = a["exception.stacktrace"];
  const tokensIn = a["gen_ai.usage.input_tokens"];
  const tokensOut = a["gen_ai.usage.output_tokens"];
  const rows = Object.entries(a).filter(([k]) => !HIDDEN.has(k));
  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <KindPill kind={span.kind} />
        <span className="font-mono text-sm break-all">{span.name}</span>
        <span className="text-xs text-muted-foreground">{formatDuration(span.duration_ms)}</span>
        {(tokensIn !== undefined || tokensOut !== undefined) && (
          <span className="text-xs text-muted-foreground">
            tokens {formatTokens(tokensIn)} in · {formatTokens(tokensOut)} out
          </span>
        )}
      </div>
      {(error !== undefined || isErrorSpan(span)) && (
        <Block title="Error">
          <p className="flex items-start gap-1.5 text-sm text-red-300">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{" "}
            {String(error ?? span.status ?? "error")}
          </p>
          {stack !== undefined && <Pre className="text-red-200/80">{String(stack)}</Pre>}
        </Block>
      )}
      {body !== undefined && (
        <Block title="Request body">
          <Pre>{pretty(body)}</Pre>
        </Block>
      )}
      {span.logs.length > 0 && (
        <Block title="Logs">
          <ul className="space-y-1">
            {span.logs.map((l, i) => (
              <li key={i} className="rounded border border-border px-2 py-1 font-mono text-[11px]">
                {l.time_ns && (
                  <span className="mr-2 text-muted-foreground">
                    {nsToDate(l.time_ns)?.toLocaleTimeString()}
                  </span>
                )}
                {l.name ?? l.message ?? pretty(l)}
                {l.attributes && Object.keys(l.attributes).length > 0 && (
                  <Pre className="mt-1">{pretty(l.attributes)}</Pre>
                )}
              </li>
            ))}
          </ul>
        </Block>
      )}
      <Block title="Attributes">
        {rows.length ? (
          <table className="w-full text-[11px]">
            <tbody>
              {rows.map(([k, v]) => (
                <tr key={k} className="border-b border-border/50 align-top">
                  <td className="py-1 pr-3 font-mono whitespace-nowrap text-muted-foreground">
                    {k}
                  </td>
                  <td className="py-1 font-mono break-all whitespace-pre-wrap">{pretty(v)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="text-xs text-muted-foreground">None.</p>
        )}
      </Block>
    </div>
  );
}

export function RuleVerdicts({
  rules,
  onPick,
}: {
  rules: RuleVerdictRow[];
  onPick?: ((spanId: string) => void) | undefined;
}) {
  if (!rules.length) return null;
  return (
    <div className="rounded-lg border border-border">
      <p className="border-b border-border px-3 py-1.5 text-xs font-semibold">Rule verdicts</p>
      <ul className="divide-y divide-border">
        {rules.map((r) => (
          <li key={r.span_id}>
            <button
              type="button"
              className="flex w-full items-start gap-2 px-3 py-1.5 text-left text-xs hover:bg-accent/40"
              onClick={() => onPick?.(r.span_id)}
            >
              <VerdictPill verdict={r.verdict} />
              <span className="font-medium">{r.rule ?? "rule"}</span>
              {r.reason && (
                <span className="min-w-0 flex-1 truncate text-muted-foreground">{r.reason}</span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function TraceView({ detail }: { detail: TraceDetail }) {
  const tree = useMemo(() => buildTree(detail.spans), [detail.spans]);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const rows = useMemo(() => flatten(tree, collapsed), [tree, collapsed]);
  const [picked, setPicked] = useState<string | null>(detail.root?.span_id ?? null);
  const span = detail.spans.find((s) => s.span_id === picked) ?? detail.root ?? null;
  const t0 = Math.min(...detail.spans.map((s) => s.start_time_ns ?? Infinity));
  const total = Math.max(1, ...detail.spans.map((s) => (s.end_time_ns ?? 0) - t0));
  const started = nsToDate(detail.trace.start_time_ns);
  const c = detail.rule_counts;

  const toggle = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <KindPill kind={detail.trace.kind} />
        <h2 className="font-mono text-base font-semibold break-all">
          {detail.trace.name || detail.trace.trace_id}
        </h2>
        {detail.trace.error && (
          <span className="rounded-full border border-red-500/30 bg-red-500/15 px-2 py-px text-[10px] text-red-300">
            Error
          </span>
        )}
        <span className="text-xs text-muted-foreground">
          {started?.toLocaleString()} · {formatDuration(detail.trace.duration_ms)} ·{" "}
          {detail.spans.length} spans
        </span>
        {(c.pass || c.fixed || c.warn || c.fail) > 0 && (
          <span className="text-xs text-muted-foreground">
            rules: {c.pass} pass · {c.fixed} fixed · {c.warn} warn · {c.fail} fail
          </span>
        )}
        <span className="ml-auto">
          <OpenInConsole url={detail.trace.console_url} />
        </span>
      </div>
      {detail.truncated && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-200">
          This trace has more spans than are shown here. Open it in {PROVIDER.observability} for all
          of them.
        </p>
      )}
      <RuleVerdicts rules={detail.rules} onPick={setPicked} />
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="max-h-[70vh] overflow-auto rounded-lg border border-border">
          {rows.map(({ span: s, depth, children }) => {
            const left = (((s.start_time_ns ?? t0) - t0) / total) * 100;
            const width = Math.max(
              0.5,
              (((s.end_time_ns ?? s.start_time_ns ?? t0) - (s.start_time_ns ?? t0)) / total) * 100,
            );
            const err = isErrorSpan(s);
            return (
              <div
                key={s.span_id}
                role="button"
                tabIndex={0}
                onClick={() => setPicked(s.span_id)}
                onKeyDown={(e) => e.key === "Enter" && setPicked(s.span_id)}
                className={cn(
                  "flex cursor-pointer items-center gap-2 border-b border-border/50 px-2 py-1 text-xs hover:bg-accent/40",
                  picked === s.span_id && "bg-accent/60",
                )}
              >
                <div
                  className="flex min-w-0 flex-1 items-center gap-1"
                  style={{ paddingLeft: depth * 14 }}
                >
                  {children.length ? (
                    <button
                      type="button"
                      aria-label={collapsed.has(s.span_id) ? "Expand" : "Collapse"}
                      onClick={(e) => {
                        e.stopPropagation();
                        toggle(s.span_id);
                      }}
                    >
                      {collapsed.has(s.span_id) ? (
                        <ChevronRight className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                  ) : (
                    <span className="w-3.5" />
                  )}
                  <KindPill kind={s.kind} className="shrink-0" />
                  <span className={cn("truncate font-mono", err && "text-red-300")}>{s.name}</span>
                </div>
                <div className="relative h-2 w-28 shrink-0 rounded bg-muted/40">
                  <div
                    className={cn(
                      "absolute top-0 h-2 rounded",
                      err ? "bg-red-400" : "bg-primary/70",
                    )}
                    style={{ left: `${left}%`, width: `${width}%` }}
                  />
                </div>
                <span className="w-16 shrink-0 text-right text-muted-foreground tabular-nums">
                  {formatDuration(s.duration_ms)}
                </span>
              </div>
            );
          })}
        </div>
        <div className="max-h-[70vh] overflow-auto rounded-lg border border-border">
          {span ? (
            <SpanDetail span={span} />
          ) : (
            <p className="p-3 text-sm text-muted-foreground">Pick a span.</p>
          )}
        </div>
      </div>
    </div>
  );
}
