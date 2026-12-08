/**
 * The left column of the Industry knowledge page: the industry › domain › subdomain tree with item
 * counts, and the `NodeSelect` cascading picker the dialogs use. The root is a bounded flex
 * column so an expanded tree scrolls inside its parent instead of overflowing it.
 */
import { useMemo, useState } from "react";
import { ChevronRight, Globe2, Search } from "lucide-react";

import type { IndustryNode } from "@/api/industry";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import { SELECT_CLASS } from "./labels";
import { ancestorsOf, type TreeIndex } from "./tree";

export type { TreeIndex } from "./tree";

function Counts({ node }: { node: IndustryNode }) {
  const approvedHere = node.counts.active;
  const below = node.counts.approved_below;
  const waiting = node.counts.proposed;
  return (
    <span className="ml-auto flex shrink-0 items-center gap-1 text-[10px] tabular-nums">
      {(approvedHere > 0 || below > 0) && (
        <span className="rounded-full bg-emerald-500/15 px-1.5 text-emerald-300">
          {approvedHere}
          {below > 0 ? ` +${below}` : ""}
        </span>
      )}
      {waiting > 0 && (
        <span className="rounded-full bg-amber-500/15 px-1.5 text-amber-300">{waiting}</span>
      )}
    </span>
  );
}

export function IndustryTree({
  index,
  selected,
  onSelect,
}: {
  index: TreeIndex;
  selected: string | null;
  onSelect: (id: string | null) => void;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<Set<string>>(() => new Set(ancestorsOf(index, selected)));
  const q = query.trim().toLowerCase();

  // Matches plus their ancestors stay visible while searching.
  const visible = useMemo(() => {
    if (!q) return null;
    const keep = new Set<string>();
    for (const n of index.byId.values()) {
      if (n.label.toLowerCase().includes(q)) {
        keep.add(n.id);
        for (const a of ancestorsOf(index, n.id)) keep.add(a);
      }
    }
    return keep;
  }, [index, q]);

  const toggle = (id: string) =>
    setOpen((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const render = (nodes: IndustryNode[], depth: number) =>
    nodes
      .filter((n) => !visible || visible.has(n.id))
      .map((n) => {
        const kids = index.children.get(n.id) ?? [];
        const expanded = !!visible || open.has(n.id);
        return (
          <li key={n.id}>
            <div
              className={cn(
                "flex items-center gap-1 rounded-md py-1 pr-2 text-sm",
                selected === n.id ? "bg-accent text-accent-foreground" : "hover:bg-accent/50",
              )}
              style={{ paddingLeft: 4 + depth * 14 }}
            >
              {kids.length ? (
                <button
                  type="button"
                  onClick={() => toggle(n.id)}
                  aria-label={expanded ? "Collapse" : "Expand"}
                  className="text-muted-foreground"
                >
                  <ChevronRight
                    className={cn("h-3.5 w-3.5 transition-transform", expanded && "rotate-90")}
                  />
                </button>
              ) : (
                <span className="w-3.5" />
              )}
              <button
                type="button"
                className="min-w-0 flex-1 truncate text-left"
                onClick={() => onSelect(n.id)}
              >
                {n.label}
              </button>
              <Counts node={n} />
            </div>
            {kids.length > 0 && expanded && <ul>{render(kids, depth + 1)}</ul>}
          </li>
        );
      });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="relative mb-2">
        <Search className="absolute top-1/2 left-2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search industries"
          className="h-8 pl-7 text-xs"
        />
      </div>
      <ul className="custom-scrollbar min-h-0 flex-1 overflow-y-auto">
        <li>
          <button
            type="button"
            onClick={() => onSelect(null)}
            className={cn(
              "flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-sm",
              selected === null ? "bg-accent text-accent-foreground" : "hover:bg-accent/50",
            )}
          >
            <Globe2 className="h-3.5 w-3.5" /> All industries
          </button>
        </li>
        {render(index.roots, 0)}
      </ul>
    </div>
  );
}

/** Industry → domain → subdomain; the value is the deepest node chosen. */
export function NodeSelect({
  index,
  value,
  onChange,
  disabled,
}: {
  index: TreeIndex;
  value: string | null;
  onChange: (id: string | null) => void;
  disabled?: boolean;
}) {
  const chain = value ? [...ancestorsOf(index, value)].reverse().concat(value) : [];
  const levels: Array<{ options: IndustryNode[]; value: string; whole: string }> = [];
  levels.push({ options: index.roots, value: chain[0] ?? "", whole: "" });
  if (chain[0])
    levels.push({
      options: index.children.get(chain[0]) ?? [],
      value: chain[1] ?? "",
      whole: "Whole industry",
    });
  if (chain[1])
    levels.push({
      options: index.children.get(chain[1]) ?? [],
      value: chain[2] ?? "",
      whole: "Whole domain",
    });
  return (
    <div className="flex flex-wrap gap-2">
      {levels.map((lvl, i) =>
        lvl.options.length ? (
          <select
            key={i}
            className={SELECT_CLASS}
            value={lvl.value}
            disabled={disabled}
            onChange={(e) => onChange(e.target.value || (i > 0 ? (chain[i - 1] ?? null) : null))}
          >
            <option value="">{i === 0 ? "Choose an industry" : lvl.whole}</option>
            {lvl.options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </select>
        ) : null,
      )}
    </div>
  );
}
