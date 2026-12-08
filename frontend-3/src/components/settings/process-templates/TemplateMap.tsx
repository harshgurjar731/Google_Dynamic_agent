/**
 * The classification as a tree, showing which nodes set their own template (a filled badge with its
 * name) and which inherit one (a quiet "inherits" note). Jumping to a node from the detail panel
 * reveals its row.
 */
import { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";

import { pathTo, type MapNode } from "./model";

/** Open down to processes; subprocess lists stay folded. */
export const defaultOpen = (n: MapNode) => n.depth < 2;

function Row({
  node,
  selected,
  onSelect,
  open,
  toggle,
}: {
  node: MapNode;
  selected: string;
  onSelect: (key: string) => void;
  open: Set<string>;
  toggle: (k: string) => void;
}) {
  const isOpen = open.has(node.key);
  return (
    <li>
      <div
        className={cn(
          "flex items-center gap-1.5 rounded-md py-1 pr-2 text-sm hover:bg-muted/50",
          selected === node.key && "bg-primary/10 ring-1 ring-primary/40",
        )}
        style={{ paddingLeft: `${node.depth * 14 + 4}px` }}
        data-key={node.key}
      >
        {node.children.length ? (
          <button
            type="button"
            aria-label={isOpen ? "Collapse" : "Expand"}
            onClick={() => toggle(node.key)}
          >
            <ChevronRight className={cn("h-3.5 w-3.5 transition", isOpen && "rotate-90")} />
          </button>
        ) : (
          <span className="w-3.5" />
        )}
        <button
          type="button"
          className="min-w-0 flex-1 truncate text-left"
          onClick={() => onSelect(node.key)}
        >
          {node.label}
        </button>
        {node.own ? (
          <span className="max-w-40 truncate rounded bg-primary/15 px-1.5 py-0.5 text-[10px] text-primary">
            {node.own.name} v{node.own.version}
          </span>
        ) : (
          <span className="text-[10px] text-muted-foreground">inherits</span>
        )}
      </div>
      {isOpen && node.children.length > 0 && (
        <ul>
          {node.children.map((c) => (
            <Row
              key={c.key}
              node={c}
              selected={selected}
              onSelect={onSelect}
              open={open}
              toggle={toggle}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

export function TemplateMap({
  map,
  selected,
  onSelect,
}: {
  map: MapNode;
  selected: string;
  onSelect: (key: string) => void;
}) {
  const [open, setOpen] = useState<Set<string>>(() => {
    const s = new Set<string>();
    const walk = (n: MapNode) => {
      if (defaultOpen(n)) s.add(n.key);
      n.children.forEach(walk);
    };
    walk(map);
    return s;
  });
  // Reveal the selected row (jumping from the detail panel).
  useEffect(() => {
    const path = pathTo(map, selected);
    if (!path) return;
    setOpen((s) =>
      path.slice(0, -1).every((k) => s.has(k)) ? s : new Set([...s, ...path.slice(0, -1)]),
    );
    window.requestAnimationFrame(() =>
      document
        .querySelector(`[data-key="${CSS.escape(selected)}"]`)
        ?.scrollIntoView({ block: "nearest" }),
    );
  }, [map, selected]);
  const toggle = (k: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      return n;
    });
  return (
    <ul className="max-h-[560px] overflow-y-auto">
      <Row node={map} selected={selected} onSelect={onSelect} open={open} toggle={toggle} />
    </ul>
  );
}
