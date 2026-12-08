/**
 * The settings control for `UI_NAV_LAYOUT`: reorder the sidebar's pages (drag or arrows), show or
 * hide each, and rename each feature's sidebar label, page title, page description and tab name.
 * Edits go into the Settings page's draft. A page moves only within its own section, and dragging is
 * disabled while a row's texts are open, because a draggable parent fights text selection.
 */
import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ChevronDown, Eye, EyeOff, GripVertical, Lock } from "lucide-react";

import { Input } from "@/components/ui/input";
import {
  LOCKED_NAV,
  NAV_ITEMS,
  TEXT_FIELDS,
  groupRows,
  parseNavLayout,
  serializeNavLayout,
  type NavLayout,
  type TextField,
} from "@/components/layout/nav-items";
import { cn } from "@/lib/utils";

const FIELD_LABEL: Record<TextField, string> = {
  label: "Sidebar label",
  title: "Page title",
  description: "Page description",
  tab: "Tab name",
};

function Field({
  field,
  value,
  placeholder,
  onChange,
}: {
  field: TextField;
  value: string;
  placeholder: string;
  onChange: (v: string) => void;
}) {
  return (
    <label className="block space-y-0.5">
      <span className="text-[11px] text-muted-foreground">{FIELD_LABEL[field]}</span>
      <Input
        className="h-8 text-xs"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

function TextEditor({
  id,
  layout,
  setLayout,
}: {
  id: string;
  layout: NavLayout;
  setLayout: (l: NavLayout) => void;
}) {
  const item = NAV_ITEMS.find((i) => i.id === id);
  const texts = layout.texts[id] ?? {};
  return (
    <div className="grid gap-2 border-t border-border p-2 sm:grid-cols-2">
      {TEXT_FIELDS.map((f) => (
        <Field
          key={f}
          field={f}
          value={texts[f] ?? ""}
          placeholder={String((item as Record<string, unknown> | undefined)?.[f] ?? "")}
          onChange={(v) => {
            const next = { ...texts, [f]: v };
            if (!v) delete next[f];
            setLayout({ ...layout, texts: { ...layout.texts, [id]: next } });
          }}
        />
      ))}
    </div>
  );
}

export function NavLayoutEditor({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  const layout = useMemo(() => parseNavLayout(value), [value]);
  const rows = groupRows(layout);
  const [open, setOpen] = useState<string | null>(null);
  const [dragging, setDragging] = useState<{ group: string; id: string } | null>(null);
  const setLayout = (l: NavLayout) => onChange(serializeNavLayout(l));

  const move = (group: string, ids: string[], from: number, to: number) => {
    if (to < 0 || to >= ids.length || from === to) return;
    const next = [...ids];
    const [x] = next.splice(from, 1);
    next.splice(to, 0, x!);
    setLayout({ ...layout, order: { ...layout.order, [group]: next } });
  };
  const toggleHidden = (id: string) =>
    setLayout({
      ...layout,
      hidden: layout.hidden.includes(id)
        ? layout.hidden.filter((h) => h !== id)
        : [...layout.hidden, id],
    });

  return (
    <div className="space-y-3">
      {rows.map(({ group, items }) => {
        const ids = items.map((i) => i.id);
        return (
          <div key={group.id}>
            <p className="mb-1 text-[11px] font-semibold text-muted-foreground uppercase">
              {group.label}
            </p>
            <ul className="divide-y divide-border rounded-md border border-border">
              {items.map((it, idx) => {
                const hidden = layout.hidden.includes(it.id);
                const locked = LOCKED_NAV.has(it.id);
                const isOpen = open === it.id;
                return (
                  <li
                    key={it.id}
                    draggable={!isOpen}
                    onDragStart={() => setDragging({ group: group.id, id: it.id })}
                    onDragOver={(e) => dragging?.group === group.id && e.preventDefault()}
                    onDrop={() => {
                      if (dragging?.group === group.id)
                        move(group.id, ids, ids.indexOf(dragging.id), idx);
                      setDragging(null);
                    }}
                    onDragEnd={() => setDragging(null)}
                    className={cn("bg-card", hidden && "opacity-60")}
                  >
                    <div className="flex items-center gap-2 px-2 py-1.5 text-sm">
                      <GripVertical
                        className={cn("h-4 w-4 text-muted-foreground", !isOpen && "cursor-grab")}
                      />
                      <span className="flex-1 truncate">
                        {layout.texts[it.id]?.label || it.label}
                      </span>
                      <button
                        type="button"
                        aria-label="Move up"
                        disabled={idx === 0}
                        onClick={() => move(group.id, ids, idx, idx - 1)}
                        className="disabled:opacity-30"
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label="Move down"
                        disabled={idx === items.length - 1}
                        onClick={() => move(group.id, ids, idx, idx + 1)}
                        className="disabled:opacity-30"
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </button>
                      {locked ? (
                        <Lock
                          className="h-3.5 w-3.5 text-muted-foreground"
                          aria-label="Always shown"
                        />
                      ) : (
                        <button
                          type="button"
                          aria-label={hidden ? "Show" : "Hide"}
                          onClick={() => toggleHidden(it.id)}
                        >
                          {hidden ? (
                            <EyeOff className="h-3.5 w-3.5" />
                          ) : (
                            <Eye className="h-3.5 w-3.5" />
                          )}
                        </button>
                      )}
                      <button
                        type="button"
                        aria-label="Rename"
                        onClick={() => setOpen(isOpen ? null : it.id)}
                      >
                        <ChevronDown
                          className={cn("h-3.5 w-3.5 transition", isOpen && "rotate-180")}
                        />
                      </button>
                    </div>
                    {isOpen && <TextEditor id={it.id} layout={layout} setLayout={setLayout} />}
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
