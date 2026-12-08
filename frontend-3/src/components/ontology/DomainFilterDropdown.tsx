/**
 * The list pages' domain filter: a popover with the domain tree and multi-select. Portalled to the
 * body (the radix popover does so), so the panel is not clipped by the blurred filter bar's
 * stacking context.
 */
import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Filter, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { Concept } from "@/types";

import type { DomainTreeIndex } from "./domainTree";

function Branch({
  tree,
  node,
  depth,
  selected,
  toggle,
  open,
  setOpen,
  match,
}: {
  tree: DomainTreeIndex;
  node: Concept;
  depth: number;
  selected: Set<string>;
  toggle: (id: string) => void;
  open: Set<string>;
  setOpen: (id: string) => void;
  match: Set<string> | null;
}) {
  if (match && !match.has(node.id)) return null;
  const kids = tree.children.get(node.id) ?? [];
  const expanded = open.has(node.id) || !!match;
  return (
    <>
      <div className="flex items-center gap-1.5 py-0.5 text-sm" style={{ paddingLeft: depth * 14 }}>
        {kids.length ? (
          <button
            type="button"
            onClick={() => setOpen(node.id)}
            aria-label={expanded ? "Collapse" : "Expand"}
          >
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
          </button>
        ) : (
          <span className="w-3.5" />
        )}
        <Checkbox
          checked={selected.has(node.id)}
          onCheckedChange={() => toggle(node.id)}
          id={`dom-${node.id}`}
        />
        <label htmlFor={`dom-${node.id}`} className="cursor-pointer truncate">
          {node.label}
        </label>
      </div>
      {expanded &&
        kids.map((k) => (
          <Branch
            key={k.id}
            tree={tree}
            node={k}
            depth={depth + 1}
            selected={selected}
            toggle={toggle}
            open={open}
            setOpen={setOpen}
            match={match}
          />
        ))}
    </>
  );
}

export function DomainFilterDropdown({
  tree,
  selected,
  onChange,
}: {
  tree: DomainTreeIndex;
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const [q, setQ] = useState("");
  const [open, setOpenSet] = useState<Set<string>>(() => new Set());
  const sel = useMemo(() => new Set(selected), [selected]);
  const match = useMemo(() => {
    const term = q.trim().toLowerCase();
    if (!term) return null;
    const keep = new Set<string>();
    for (const c of tree.byId.values()) {
      if (!c.label.toLowerCase().includes(term)) continue;
      let cur: Concept | undefined = c;
      while (cur && !keep.has(cur.id)) {
        keep.add(cur.id);
        cur = cur.parent_id ? tree.byId.get(cur.parent_id) : undefined;
      }
    }
    return keep;
  }, [q, tree]);
  const toggle = (id: string) =>
    onChange(sel.has(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  const setOpen = (id: string) =>
    setOpenSet((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm">
          <Filter /> Domains{selected.length ? ` (${selected.length})` : ""}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-2">
        <div className="mb-2 flex items-center gap-1">
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search domains"
            className="h-8"
          />
          {selected.length > 0 && (
            <Button
              size="icon"
              variant="ghost"
              className="h-8 w-8"
              aria-label="Clear"
              onClick={() => onChange([])}
            >
              <X />
            </Button>
          )}
        </div>
        <div className="max-h-80 overflow-auto">
          {tree.roots.length ? (
            tree.roots.map((r) => (
              <Branch
                key={r.id}
                tree={tree}
                node={r}
                depth={0}
                selected={sel}
                toggle={toggle}
                open={open}
                setOpen={setOpen}
                match={match}
              />
            ))
          ) : (
            <p className="p-2 text-xs text-muted-foreground">No domains yet.</p>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
