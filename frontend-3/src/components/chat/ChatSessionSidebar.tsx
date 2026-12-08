/** The list of chat sessions beside the playground and agent chat: create, select, rename and delete. */
import { useState } from "react";
import { Check, MessageSquare, Pencil, Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { ChatSession } from "@/types";

export function ChatSessionSidebar({
  sessions,
  activeId,
  onSelect,
  onNew,
  onRename,
  onDelete,
  className,
}: {
  sessions: ChatSession[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  className?: string | undefined;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const sorted = [...sessions].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  const commit = () => {
    if (editing && title.trim()) onRename(editing, title.trim());
    setEditing(null);
  };
  return (
    <aside className={cn("flex h-full w-60 shrink-0 flex-col border-r border-border", className)}>
      <div className="p-2">
        <Button variant="outline" size="sm" className="w-full" onClick={onNew}>
          <Plus /> New session
        </Button>
      </div>
      <ul className="custom-scrollbar flex-1 space-y-0.5 overflow-y-auto px-2 pb-2">
        {sorted.map((s) => (
          <li key={s.id}>
            {editing === s.id ? (
              <div className="flex items-center gap-1">
                <Input
                  value={title}
                  autoFocus
                  className="h-7 text-xs"
                  onChange={(e) => setTitle(e.target.value)}
                  onBlur={commit}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commit();
                    if (e.key === "Escape") setEditing(null);
                  }}
                />
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  onClick={commit}
                  aria-label="Save"
                >
                  <Check />
                </Button>
              </div>
            ) : (
              <div
                className={cn(
                  "group flex items-center gap-2 rounded-md px-2 py-1.5 text-sm",
                  s.id === activeId ? "bg-accent text-accent-foreground" : "hover:bg-accent/50",
                )}
              >
                <button
                  type="button"
                  className="flex min-w-0 flex-1 items-center gap-2 text-left"
                  onClick={() => onSelect(s.id)}
                >
                  <MessageSquare className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate">{s.title}</span>
                </button>
                <button
                  type="button"
                  className="opacity-0 group-hover:opacity-100"
                  aria-label="Rename"
                  onClick={() => {
                    setEditing(s.id);
                    setTitle(s.title);
                  }}
                >
                  <Pencil className="h-3 w-3" />
                </button>
                <button
                  type="button"
                  className="opacity-0 group-hover:opacity-100"
                  aria-label="Delete"
                  onClick={() => onDelete(s.id)}
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            )}
          </li>
        ))}
        {!sorted.length && (
          <li className="px-2 py-4 text-center text-xs text-muted-foreground">No sessions yet.</li>
        )}
      </ul>
    </aside>
  );
}
