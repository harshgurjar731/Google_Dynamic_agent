/**
 * A card for one workflow, with its source and deploy badges, created date, and the action icons
 * the caller's role allows. Only allowed actions are shown; the server enforces them too.
 */
import type { ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import {
  Archive,
  ArchiveRestore,
  Bot,
  Copy,
  History,
  Package,
  Pencil,
  Play,
  Rocket,
  Sparkles,
  Tags,
  Wand2,
  Workflow,
  type LucideIcon,
} from "lucide-react";

import type { WorkflowListItem } from "@/api";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useAllowed } from "@/lib/policy";
import { cn } from "@/lib/utils";

export const actionClass =
  "inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground disabled:opacity-40";

function IconAction({
  icon: Icon,
  label,
  onClick,
  to,
  disabled,
}: {
  icon: LucideIcon;
  label: string;
  onClick?: () => void;
  to?: string;
  disabled?: boolean;
}) {
  const inner = <Icon className="h-3.5 w-3.5" />;
  const el = to ? (
    <Link to={to} className={actionClass} aria-label={label} onClick={(e) => e.stopPropagation()}>
      {inner}
    </Link>
  ) : (
    <button
      type="button"
      className={actionClass}
      aria-label={label}
      disabled={disabled}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onClick?.();
      }}
    >
      {inner}
    </button>
  );
  return (
    <Tooltip>
      <TooltipTrigger asChild>{el}</TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

export function DeployBadge({ deployed }: { deployed?: boolean | undefined }) {
  return deployed ? (
    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-px text-[10px] text-emerald-300">
      <Rocket className="h-2.5 w-2.5" /> Published
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 rounded-full border border-border px-1.5 py-px text-[10px] text-muted-foreground">
      Draft
    </span>
  );
}

export function SourceBadge({ source, name }: { source?: string | undefined; name?: string }) {
  const copy = name ? /_copy(_\d+)?$/.test(name) : false;
  const meta = copy
    ? { icon: Copy, label: "Copy" }
    : source === "planner"
      ? { icon: Sparkles, label: "AI planner" }
      : source === "builder"
        ? { icon: Pencil, label: "Builder" }
        : null;
  if (!meta) return null;
  const Icon = meta.icon;
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/40 px-1.5 py-px text-[10px] text-muted-foreground">
      <Icon className="h-2.5 w-2.5" /> {meta.label}
    </span>
  );
}

export function WorkflowCard({
  workflow,
  onRun,
  onPublish,
  onArchive,
  onUnarchive,
  onDeploy,
  onClassify,
  onHistory,
  footer,
  className,
}: {
  workflow: WorkflowListItem;
  onRun?: (() => void) | undefined;
  onPublish?: (() => void) | undefined;
  onArchive?: (() => void) | undefined;
  onUnarchive?: (() => void) | undefined;
  onDeploy?: (() => void) | undefined;
  onClassify?: (() => void) | undefined;
  onHistory?: (() => void) | undefined;
  footer?: ReactNode;
  className?: string | undefined;
}) {
  const allowed = useAllowed();
  const n = encodeURIComponent(workflow.name);
  const base = `/workflows/${n}`;
  const canEdit = allowed("PUT", `/api/workflows/${n}`);
  const canRun = allowed("POST", `/api/workflows/${n}/execute`);
  const canPublish = allowed("POST", `/api/workflows/${n}/publish`);
  const canArchive = allowed("PUT", `/api/workflows/${n}/archive`);
  const canDeploy = allowed("GET", `/api/workflows/${n}/deployment/manifest`);
  const canClassify =
    allowed("PUT", `/api/ontology/annotations/workflow/${n}`) ||
    allowed("POST", `/api/ontology/annotations`);
  const steps = workflow.step_count ?? workflow.steps?.length ?? 0;
  const agents = (workflow.steps ?? []).filter((s) => s.type === "agent").length;
  return (
    <Link
      to={base}
      data-card-footer
      className={cn(
        "group relative flex flex-col gap-2 rounded-xl border border-border bg-card p-4 pb-10 transition-colors hover:border-border-strong",
        workflow.archived && "opacity-70",
        className,
      )}
    >
      <div className="flex items-start gap-2.5">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Workflow className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-mono text-sm font-medium" title={workflow.name}>
            {workflow.name}
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            <DeployBadge deployed={workflow.is_deployed} />
            <SourceBadge source={workflow.source} name={workflow.name} />
          </div>
        </div>
      </div>
      {workflow.description && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{workflow.description}</p>
      )}
      <p className="flex items-center gap-3 text-[11px] text-muted-foreground">
        <span>
          {steps} step{steps === 1 ? "" : "s"}
        </span>
        {agents > 0 && (
          <span className="flex items-center gap-1">
            <Bot className="h-3 w-3" /> {agents}
          </span>
        )}
        <CreatedAt value={workflow.created_at} />
      </p>
      {footer}
      <div className="absolute bottom-2 left-2 flex items-center gap-0.5">
        {canRun &&
          !workflow.archived &&
          (onRun ? (
            <IconAction icon={Play} label="Run" onClick={onRun} />
          ) : (
            <IconAction icon={Play} label="Run" to={`${base}/execute`} />
          ))}
        {canEdit && !workflow.archived && (
          <IconAction icon={Pencil} label="Edit" to={`${base}/edit`} />
        )}
        {canEdit && !workflow.archived && (
          <IconAction icon={Wand2} label="Refine with AI" to={`${base}/refine`} />
        )}
        {canPublish && onPublish && !workflow.archived && (
          <IconAction icon={Rocket} label="Publish" onClick={onPublish} />
        )}
        {canDeploy && onDeploy && <IconAction icon={Package} label="Deploy" onClick={onDeploy} />}
        {canClassify && onClassify && (
          <IconAction icon={Tags} label="Classify" onClick={onClassify} />
        )}
        {onHistory && <IconAction icon={History} label="Run history" onClick={onHistory} />}
        {canArchive && onArchive && !workflow.archived && (
          <IconAction icon={Archive} label="Archive" onClick={onArchive} />
        )}
        {canArchive && onUnarchive && workflow.archived && (
          <IconAction icon={ArchiveRestore} label="Restore" onClick={onUnarchive} />
        )}
      </div>
    </Link>
  );
}
