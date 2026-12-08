/**
 * `/workflows/new`: choose how to create a workflow — let the AI planner design it, draw it in
 * the visual builder, or copy an existing one into the builder. Each path has an inline SVG
 * illustration; recent planning runs and an at-a-glance summary sit underneath.
 */
import { useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowRight, Copy, Loader2, PencilRuler, Sparkles } from "lucide-react";

import { workflowsApi, type WorkflowListItem } from "@/api";
import { QK } from "@/api/queryKeys";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PROVIDER } from "@/lib/provider";
import { formatRelative, parseServerTime } from "@/lib/status";
import { useRunsStore, type TrackedRun } from "@/stores/runs";

export const Route = createFileRoute("/workflows/new/")({
  head: () => ({ meta: [{ title: "New workflow — Agentic AI Design Patterns" }] }),
  component: NewWorkflowPage,
});

// ── illustrations ─────────────────────────────────────────────────────

function SvgNode({
  x,
  y,
  w = 46,
  h = 18,
  tone = "primary",
  label,
}: {
  x: number;
  y: number;
  w?: number;
  h?: number;
  tone?: "primary" | "muted" | "accent";
  label?: string;
}) {
  const fill =
    tone === "primary"
      ? "hsl(var(--primary) / 0.18)"
      : tone === "accent"
        ? "rgb(16 185 129 / 0.18)"
        : "hsl(var(--muted-foreground) / 0.12)";
  const stroke =
    tone === "primary"
      ? "hsl(var(--primary))"
      : tone === "accent"
        ? "rgb(16 185 129)"
        : "hsl(var(--muted-foreground) / 0.6)";
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={5} fill={fill} stroke={stroke} strokeWidth={1} />
      {label && (
        <text
          x={x + w / 2}
          y={y + h / 2 + 3}
          textAnchor="middle"
          fontSize={8}
          fill="currentColor"
          opacity={0.8}
        >
          {label}
        </text>
      )}
    </g>
  );
}

function Edge({
  from,
  to,
  dashed = false,
}: {
  from: [number, number];
  to: [number, number];
  dashed?: boolean;
}) {
  const [x1, y1] = from;
  const [x2, y2] = to;
  const mx = (x1 + x2) / 2;
  return (
    <path
      d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`}
      fill="none"
      stroke="hsl(var(--muted-foreground) / 0.6)"
      strokeWidth={1}
      strokeDasharray={dashed ? "3 3" : undefined}
    />
  );
}

/** A goal sentence fanning out into a built flow. */
function PlannerArt() {
  return (
    <svg viewBox="0 0 220 90" className="h-24 w-full text-foreground" aria-hidden>
      <rect
        x={6}
        y={34}
        width={58}
        height={22}
        rx={11}
        fill="hsl(var(--primary) / 0.1)"
        stroke="hsl(var(--primary) / 0.6)"
        strokeDasharray="3 2"
      />
      <text x={35} y={48} textAnchor="middle" fontSize={8} fill="currentColor" opacity={0.8}>
        goal
      </text>
      <Edge from={[64, 45]} to={[92, 18]} dashed />
      <Edge from={[64, 45]} to={[92, 45]} dashed />
      <Edge from={[64, 45]} to={[92, 72]} dashed />
      <SvgNode x={92} y={9} label="agent" />
      <SvgNode x={92} y={36} label="activity" tone="muted" />
      <SvgNode x={92} y={63} label="review" tone="accent" />
      <Edge from={[138, 18]} to={[166, 45]} />
      <Edge from={[138, 45]} to={[166, 45]} />
      <Edge from={[138, 72]} to={[166, 45]} />
      <SvgNode x={166} y={36} w={46} label="done" tone="accent" />
    </svg>
  );
}

/** A canvas with a grid and nodes being placed. */
function BuilderArt() {
  return (
    <svg viewBox="0 0 220 90" className="h-24 w-full text-foreground" aria-hidden>
      <defs>
        <pattern id="builder-grid" width={10} height={10} patternUnits="userSpaceOnUse">
          <circle cx={1} cy={1} r={0.7} fill="hsl(var(--muted-foreground) / 0.35)" />
        </pattern>
      </defs>
      <rect
        x={2}
        y={2}
        width={216}
        height={86}
        rx={8}
        fill="url(#builder-grid)"
        stroke="hsl(var(--border))"
      />
      <SvgNode x={16} y={36} label="start" />
      <Edge from={[62, 45]} to={[86, 24]} />
      <Edge from={[62, 45]} to={[86, 66]} />
      <SvgNode x={86} y={15} label="check" tone="muted" />
      <SvgNode x={86} y={57} label="score" tone="muted" />
      <Edge from={[132, 24]} to={[156, 45]} />
      <Edge from={[132, 66]} to={[156, 45]} />
      <SvgNode x={156} y={36} label="route" tone="accent" />
      <path d="M190,70 l8,8 l-3,1 l2,5 l-2,1 l-2,-5 l-3,2 z" fill="currentColor" opacity={0.7} />
    </svg>
  );
}

/** A small left-to-right flow used inside the copy art. */
function MiniFlow({ x, y, tone }: { x: number; y: number; tone: "primary" | "muted" }) {
  return (
    <g>
      <SvgNode x={x} y={y} w={22} h={12} tone={tone} />
      <Edge from={[x + 22, y + 6]} to={[x + 32, y + 6]} />
      <SvgNode x={x + 32} y={y} w={22} h={12} tone={tone} />
      <Edge from={[x + 54, y + 6]} to={[x + 64, y + 6]} />
      <SvgNode x={x + 64} y={y} w={22} h={12} tone={tone} />
    </g>
  );
}

/** An existing flow duplicated into a new one. */
function CopyArt() {
  return (
    <svg viewBox="0 0 220 90" className="h-24 w-full text-foreground" aria-hidden>
      <rect
        x={8}
        y={14}
        width={98}
        height={62}
        rx={8}
        fill="hsl(var(--muted-foreground) / 0.06)"
        stroke="hsl(var(--border))"
      />
      <MiniFlow x={14} y={39} tone="muted" />
      <Edge from={[106, 45]} to={[120, 45]} dashed />
      <rect
        x={120}
        y={14}
        width={98}
        height={62}
        rx={8}
        fill="hsl(var(--primary) / 0.06)"
        stroke="hsl(var(--primary) / 0.5)"
        strokeDasharray="4 3"
      />
      <MiniFlow x={126} y={39} tone="primary" />
    </svg>
  );
}

// ── parts ─────────────────────────────────────────────────────────────

function PathCard({
  icon,
  title,
  description,
  art,
  children,
  badge,
}: {
  icon: ReactNode;
  title: string;
  description: string;
  art: ReactNode;
  children: ReactNode;
  badge?: string;
}) {
  return (
    <div className="flex flex-col gap-3 rounded-2xl border border-border bg-card/60 p-4">
      <div className="rounded-xl border border-border/60 bg-background/40 p-2">{art}</div>
      <div className="flex items-center gap-2">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary/10 text-primary">
          {icon}
        </span>
        <h2 className="text-sm font-semibold">{title}</h2>
        {badge && (
          <span className="ml-auto rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-primary">
            {badge}
          </span>
        )}
      </div>
      <p className="flex-1 text-xs leading-relaxed text-muted-foreground">{description}</p>
      {children}
    </div>
  );
}

function PlanningRunRow({ run }: { run: TrackedRun }) {
  const goal = String((run.request as { goal?: string } | null | undefined)?.goal ?? run.title);
  const name = (run.result as { workflow_name?: string } | null | undefined)?.workflow_name;
  const tone =
    run.status === "completed"
      ? "text-emerald-300"
      : run.status === "running"
        ? "text-primary"
        : "text-red-300";
  return (
    <Link
      to="/workflows/new/ai"
      className="flex items-center gap-3 rounded-lg px-2 py-1.5 text-sm hover:bg-muted/40"
    >
      {run.status === "running" ? (
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" />
      ) : (
        <Sparkles className={`h-3.5 w-3.5 shrink-0 ${tone}`} />
      )}
      <span className="min-w-0 flex-1 truncate">{goal}</span>
      {name && (
        <span className="hidden truncate font-mono text-xs text-muted-foreground sm:inline">
          {name}
        </span>
      )}
      <span className={`text-xs ${tone}`}>{run.status}</span>
      <span className="w-16 text-right text-xs text-muted-foreground">
        {formatRelative(run.created_at)}
      </span>
    </Link>
  );
}

function AtAGlance({ workflows }: { workflows: WorkflowListItem[] }) {
  const deployed = workflows.filter((w) => w.is_deployed).length;
  const planned = workflows.filter((w) => w.source === "planner").length;
  const steps = workflows.reduce((n, w) => n + (w.step_count ?? w.steps?.length ?? 0), 0);
  const items: [string, number | string][] = [
    ["Workflows", workflows.length],
    ["Published", deployed],
    ["Planned by AI", planned],
    ["Avg. steps", workflows.length ? (steps / workflows.length).toFixed(1) : "—"],
  ];
  return (
    <div className="rounded-2xl border border-border bg-card/60 p-4">
      <h3 className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        At a glance
      </h3>
      <dl className="grid grid-cols-2 gap-3">
        {items.map(([label, value]) => (
          <div key={label}>
            <dt className="text-[11px] text-muted-foreground">{label}</dt>
            <dd className="text-lg font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-[11px] leading-relaxed text-muted-foreground">
        {`Published workflows are registered with the ${PROVIDER.worker}, and workflows hosted on ${PROVIDER.workflows} show up in the workflow registry too.`}
      </p>
    </div>
  );
}

// ── the page ──────────────────────────────────────────────────────────

function NewWorkflowPage() {
  const workflows = useQuery({
    queryKey: QK.workflows(false),
    queryFn: () => workflowsApi.list(false),
  });
  const [copy, setCopy] = useState("");
  const runs = useRunsStore((s) => s.runs);
  const recent = useMemo(
    () =>
      Object.values(runs)
        .filter((r) => r.kind === "workflow_plan")
        .sort((a, b) => parseServerTime(b.created_at) - parseServerTime(a.created_at))
        .slice(0, 5),
    [runs],
  );
  const list = workflows.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="New workflow"
        title="How do you want to build it?"
        description={`Every path ends with a workflow the ${PROVIDER.worker} can run — pick whichever matches how much you already know.`}
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <PathCard
          icon={<Sparkles className="h-4 w-4" />}
          title="Describe the goal"
          badge="Recommended"
          description="The AI planner breaks the goal into steps, reuses or builds the agents and activities it needs, wires the data between them and verifies the result with a dry run."
          art={<PlannerArt />}
        >
          <Button asChild>
            <Link to="/workflows/new/ai">
              Plan with AI <ArrowRight />
            </Link>
          </Button>
        </PathCard>
        <PathCard
          icon={<PencilRuler className="h-4 w-4" />}
          title="Draw it yourself"
          description="Place steps on a canvas, connect them, and configure each one's inputs, branches and reviews in the visual builder."
          art={<BuilderArt />}
        >
          <Button asChild variant="outline">
            <Link to="/workflows/new/visual">
              Open the builder <ArrowRight />
            </Link>
          </Button>
        </PathCard>
        <PathCard
          icon={<Copy className="h-4 w-4" />}
          title="Start from a copy"
          description="Duplicate an existing workflow into the builder under a new name, then change what differs."
          art={<CopyArt />}
        >
          <div className="flex gap-2">
            <Input
              list="copy-workflows"
              value={copy}
              onChange={(e) => setCopy(e.target.value)}
              placeholder={workflows.isLoading ? "Loading…" : "Workflow to copy"}
              className="h-9"
            />
            <datalist id="copy-workflows">
              {list.map((w) => (
                <option key={w.name} value={w.name} />
              ))}
            </datalist>
            <Button asChild variant="outline" disabled={!list.some((w) => w.name === copy)}>
              <Link
                to="/workflows/new/visual"
                search={{ copy }}
                disabled={!list.some((w) => w.name === copy)}
              >
                Copy
              </Link>
            </Button>
          </div>
        </PathCard>
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <div className="rounded-2xl border border-border bg-card/60 p-4">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Recent planning runs
            </h3>
            <Link to="/workflows" className="text-xs text-muted-foreground hover:text-foreground">
              All workflows
            </Link>
          </div>
          {recent.length === 0 ? (
            <p className="px-2 py-4 text-sm text-muted-foreground">
              No planning runs yet. Runs you start keep going in the background, so you can leave
              and come back.
            </p>
          ) : (
            <div className="space-y-0.5">
              {recent.map((r) => (
                <PlanningRunRow key={r.id} run={r} />
              ))}
            </div>
          )}
        </div>
        <AtAGlance workflows={list} />
      </div>
    </div>
  );
}
