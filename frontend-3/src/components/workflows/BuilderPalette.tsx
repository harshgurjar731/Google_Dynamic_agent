/**
 * The builder's palette: agents and activities (plus condition, transform and human review
 * steps), searchable, with buttons to create a new agent or activity. Tools and connectors are
 * configured on the agent, so they are not offered as steps. Items are serialised as-is for drag
 * and drop under PALETTE_MIME.
 */
import { useState, type DragEvent, type ReactNode } from "react";
import {
  Bot,
  GitBranch,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  Shuffle,
  UserCheck,
  Wrench,
} from "lucide-react";

import { ResizeHandle, useResizablePanel } from "@/components/shared/ResizeHandle";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { BuilderCatalog, StepType } from "@/types";

export interface PaletteItem {
  type: StepType;
  /** Agent id or activity name; empty for the control steps. */
  ref: string;
  label: string;
  description?: string | undefined;
}

export const PALETTE_MIME = "application/x-workflow-palette-item";

export function parsePaletteItem(e: Pick<DragEvent, "dataTransfer">): PaletteItem | null {
  const raw = e.dataTransfer.getData(PALETTE_MIME);
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as PaletteItem;
    return v && typeof v.type === "string" ? v : null;
  } catch {
    return null;
  }
}

const CONTROL_ITEMS: Array<PaletteItem & { icon: typeof Bot }> = [
  {
    type: "condition",
    ref: "",
    label: "Condition",
    description: "Branch on an expression.",
    icon: GitBranch,
  },
  {
    type: "transform",
    ref: "",
    label: "Transform",
    description: "Reshape data with a little Python.",
    icon: Shuffle,
  },
  {
    type: "human_review",
    ref: "",
    label: "Human review",
    description: "Pause for a person's decision.",
    icon: UserCheck,
  },
];

function PaletteTile({
  item,
  icon: Icon,
  onAdd,
}: {
  item: PaletteItem;
  icon: typeof Bot;
  onAdd: (item: PaletteItem) => void;
}) {
  return (
    <button
      type="button"
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData(PALETTE_MIME, JSON.stringify(item));
        e.dataTransfer.effectAllowed = "copy";
      }}
      onClick={() => onAdd(item)}
      title={item.description ?? item.label}
      className="flex w-full cursor-grab items-start gap-2 rounded-md border border-border bg-card/60 px-2 py-1.5 text-left transition-colors hover:border-primary/50 hover:bg-accent/40 active:cursor-grabbing"
    >
      <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      <span className="min-w-0">
        <span className="block truncate text-xs font-medium">{item.label}</span>
        {item.description && (
          <span className="line-clamp-2 block text-[11px] text-muted-foreground">
            {item.description}
          </span>
        )}
      </span>
    </button>
  );
}

function Section({
  title,
  count,
  action,
  children,
}: {
  title: string;
  count?: number;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="space-y-1.5">
      <div className="flex items-center justify-between">
        <p className="eyebrow">
          {title}
          {count !== undefined && <span className="ml-1 text-muted-foreground">({count})</span>}
        </p>
        {action}
      </div>
      <div className="space-y-1">{children}</div>
    </section>
  );
}

function CreateButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button variant="ghost" size="sm" className="h-6 px-1.5 text-[11px]" onClick={onClick}>
      <Plus className="h-3 w-3" /> {label}
    </Button>
  );
}

export function BuilderPalette({
  catalog,
  onAdd,
  onCreateAgent,
  onCreateActivity,
  onClose,
}: {
  catalog: BuilderCatalog | null | undefined;
  onAdd: (item: PaletteItem) => void;
  onCreateAgent?: (() => void) | undefined;
  onCreateActivity?: (() => void) | undefined;
  onClose?: (() => void) | undefined;
}) {
  const panel = useResizablePanel({
    storageKey: "builder-palette",
    defaultWidth: 260,
    min: 200,
    max: 420,
    edge: "right",
  });
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const hit = (...xs: Array<string | null | undefined>) =>
    !q || xs.some((x) => x?.toLowerCase().includes(q));

  const agents = (catalog?.agents ?? [])
    .filter((a) => hit(a.name, a.description))
    .map<PaletteItem>((a) => ({
      type: "agent",
      ref: a.id,
      label: a.name,
      description: a.description,
    }));
  const activities = (catalog?.activities ?? [])
    .filter((t) => hit(t.name, t.description))
    .map<PaletteItem>((t) => ({
      type: "tool",
      ref: t.name,
      label: t.name,
      description: t.description,
    }));
  const controls = CONTROL_ITEMS.filter((c) => hit(c.label, c.description));

  return (
    <aside
      className="relative flex h-full shrink-0 flex-col border-r border-border bg-background/60"
      style={{ width: panel.width }}
    >
      <div className="flex items-center gap-1 border-b border-border p-2">
        <div className="relative flex-1">
          <Search className="absolute top-1/2 left-2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search steps"
            className="h-8 pl-7 text-xs"
          />
        </div>
        {onClose && (
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8"
            onClick={onClose}
            aria-label="Hide the palette"
          >
            <PanelLeftClose />
          </Button>
        )}
      </div>
      <div className="custom-scrollbar flex-1 space-y-4 overflow-y-auto p-2">
        <Section
          title="Agents"
          count={agents.length}
          action={onCreateAgent && <CreateButton label="New" onClick={onCreateAgent} />}
        >
          {agents.map((a) => (
            <PaletteTile key={a.ref} item={a} icon={Bot} onAdd={onAdd} />
          ))}
          {!agents.length && (
            <p className="text-[11px] text-muted-foreground">No agents{q ? " match" : " yet"}.</p>
          )}
        </Section>
        <Section
          title="Activities"
          count={activities.length}
          action={onCreateActivity && <CreateButton label="New" onClick={onCreateActivity} />}
        >
          {activities.map((a) => (
            <PaletteTile key={a.ref} item={a} icon={Wrench} onAdd={onAdd} />
          ))}
          {!activities.length && (
            <p className="text-[11px] text-muted-foreground">
              No activities{q ? " match" : " yet"}.
            </p>
          )}
        </Section>
        <Section title="Control">
          {controls.map(({ icon, ...item }) => (
            <PaletteTile key={item.type} item={item} icon={icon} onAdd={onAdd} />
          ))}
        </Section>
        <p className="text-[11px] text-muted-foreground">
          Tools and connectors are configured on the agent, so they are not offered as steps.
        </p>
      </div>
      <ResizeHandle panel={panel} label="Resize the palette" />
    </aside>
  );
}

export function PaletteToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <Button
      variant="outline"
      size="icon"
      className={cn("h-8 w-8", open && "bg-accent")}
      onClick={onToggle}
      aria-label={open ? "Hide the palette" : "Show the palette"}
    >
      {open ? <PanelLeftClose /> : <PanelLeftOpen />}
    </Button>
  );
}
