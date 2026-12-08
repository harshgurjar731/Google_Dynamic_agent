/**
 * The tree of one industry (Domain › Subdomain › Process › Subprocess), with a document status dot
 * on every process and an add button at every level. A domain adds subdomains, and a subdomain adds
 * processes; a domain's own processes are added from its panel.
 */
import { useState } from "react";
import { ChevronDown, ChevronRight, Plus } from "lucide-react";

import type { ProcessConcept } from "@/api/processes";
import { cn } from "@/lib/utils";

import type { ProcessIndex } from "./ProcessCascadePicker";

export interface AddRequest {
  level: "domain" | "subdomain" | "process" | "subprocess";
  parentId: string;
}

export function levelOf(c: ProcessConcept): string {
  return c.level_name ?? (c.scheme_id === "process" ? "process" : "domain");
}

/** The status dot of a process: green with an active valid document, amber when stale, red when only invalid ones. */
export function docDot(c: ProcessConcept): string | null {
  if (c.scheme_id !== "process") return null;
  const d = c.documents;
  if (!d || !d.total) return "bg-muted-foreground/40";
  if (d.active_id && d.stale) return "bg-amber-400";
  if (d.active_id) return "bg-emerald-400";
  return d.invalid ? "bg-red-400" : "bg-muted-foreground/40";
}

const CHILD_LEVEL: Record<string, AddRequest["level"] | undefined> = {
  industry: "domain",
  domain: "subdomain",
  subdomain: "process",
  process: "subprocess",
};

function Node({
  index,
  node,
  depth,
  selected,
  onSelect,
  onAdd,
}: {
  index: ProcessIndex;
  node: ProcessConcept;
  depth: number;
  selected: string | null;
  onSelect: (id: string) => void;
  onAdd: (r: AddRequest) => void;
}) {
  const [open, setOpen] = useState(depth < 1);
  const kids = index.children.get(node.id) ?? [];
  const level = levelOf(node);
  const addLevel = CHILD_LEVEL[level];
  const dot = docDot(node);
  return (
    <>
      <div
        className={cn(
          "group flex items-center gap-1 rounded px-1 py-0.5 text-sm hover:bg-accent/50",
          selected === node.id && "bg-accent",
        )}
        style={{ paddingLeft: 4 + depth * 14 }}
      >
        {kids.length ? (
          <button
            type="button"
            onClick={() => setOpen(!open)}
            aria-label={open ? "Collapse" : "Expand"}
          >
            {open ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
          </button>
        ) : (
          <span className="w-3.5" />
        )}
        {dot && <span className={cn("h-2 w-2 shrink-0 rounded-full", dot)} />}
        <button
          type="button"
          className="min-w-0 flex-1 truncate text-left"
          onClick={() => onSelect(node.id)}
        >
          {node.label}
        </button>
        <span className="text-[10px] text-muted-foreground">{level}</span>
        {addLevel && (
          <button
            type="button"
            aria-label={`Add a ${addLevel}`}
            title={`Add a ${addLevel}`}
            className="invisible rounded p-0.5 group-hover:visible hover:bg-accent"
            onClick={() => onAdd({ level: addLevel, parentId: node.id })}
          >
            <Plus className="h-3 w-3" />
          </button>
        )}
      </div>
      {open &&
        kids.map((k) => (
          <Node
            key={k.id}
            index={index}
            node={k}
            depth={depth + 1}
            selected={selected}
            onSelect={onSelect}
            onAdd={onAdd}
          />
        ))}
    </>
  );
}

export function ProcessTreeNav({
  index,
  rootId,
  selected,
  onSelect,
  onAdd,
}: {
  index: ProcessIndex;
  rootId: string;
  selected: string | null;
  onSelect: (id: string) => void;
  onAdd: (r: AddRequest) => void;
}) {
  const kids = index.children.get(rootId) ?? [];
  return (
    <div className="space-y-0.5">
      {kids.map((k) => (
        <Node
          key={k.id}
          index={index}
          node={k}
          depth={0}
          selected={selected}
          onSelect={onSelect}
          onAdd={onAdd}
        />
      ))}
      <button
        type="button"
        className="flex items-center gap-1 px-1 py-1 text-xs text-muted-foreground hover:text-foreground"
        onClick={() => onAdd({ level: "domain", parentId: rootId })}
      >
        <Plus className="h-3 w-3" /> Add a domain
      </button>
    </div>
  );
}
