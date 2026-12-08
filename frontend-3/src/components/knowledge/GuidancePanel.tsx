/**
 * Build guidance: the best practices the orchestrator follows when it designs agents and
 * workflows. Distilled items (and proposals from `app/learning`) arrive as "proposed" and reach
 * builds only once approved here.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Pencil, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { knowledgeApi, type KnowledgeItem, type KnowledgeItemInput } from "@/api/knowledge";
import { Markdown } from "@/components/chat/Markdown";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

export const STRENGTH_TONE: Record<string, string> = {
  must: "bg-red-500/15 text-red-300 border-red-500/30",
  avoid: "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30",
  should: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  may: "bg-slate-500/15 text-slate-300 border-slate-500/30",
};

export function StrengthPill({ strength }: { strength: string | null | undefined }) {
  const s = strength || "may";
  return (
    <span
      className={cn(
        "rounded border px-1.5 text-[10px] uppercase",
        STRENGTH_TONE[s] ?? STRENGTH_TONE["may"],
      )}
    >
      {s}
    </span>
  );
}

const STATUS_LABEL: Record<string, string> = {
  proposed: "Proposed",
  active: "Approved",
  retired: "Retired",
  conflicting: "Conflicting",
};
const SELECT = "h-8 rounded-md border border-input bg-background px-2 text-sm";

function ItemEditorDialog({
  open,
  onOpenChange,
  item,
  categories,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  item: KnowledgeItem | null;
  categories: string[];
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState<KnowledgeItemInput>({ title: "", body: "" });
  useEffect(() => {
    if (open)
      setForm(
        item
          ? {
              title: item.title,
              body: item.body,
              category: item.category,
              strength: item.strength,
              audience: item.audience,
              subject: item.subject,
              rationale: item.rationale,
              tags: item.tags,
            }
          : {
              title: "",
              body: "",
              kind: "guidance",
              category: categories[0] ?? "best_practice",
              strength: "should",
              audience: "builder",
              subject: "both",
              status: "active",
            },
      );
  }, [open, item, categories]);
  const save = useMutation({
    mutationFn: () => (item ? knowledgeApi.update(item.id, form) : knowledgeApi.create(form)),
    onSuccess: () => {
      toast.success(item ? "Saved" : "Added");
      void qc.invalidateQueries({ queryKey: ["knowledge"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const set = (patch: Partial<KnowledgeItemInput>) => setForm((f) => ({ ...f, ...patch }));
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{item ? "Edit guidance" : "New guidance"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Title</Label>
            <Input value={form.title} onChange={(e) => set({ title: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label>Guidance (Markdown)</Label>
            <Textarea rows={6} value={form.body} onChange={(e) => set({ body: e.target.value })} />
          </div>
          <div className="grid gap-3 sm:grid-cols-4">
            <select
              className={SELECT}
              value={form.category ?? ""}
              onChange={(e) => set({ category: e.target.value })}
              aria-label="Category"
            >
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c.replace(/_/g, " ")}
                </option>
              ))}
            </select>
            <select
              className={SELECT}
              value={form.strength ?? "should"}
              onChange={(e) => set({ strength: e.target.value })}
              aria-label="Strength"
            >
              {["must", "should", "may", "avoid"].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
            <select
              className={SELECT}
              value={form.audience ?? "builder"}
              onChange={(e) => set({ audience: e.target.value })}
              aria-label="Audience"
            >
              {["builder", "runtime", "both"].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
            <select
              className={SELECT}
              value={form.subject ?? "both"}
              onChange={(e) => set({ subject: e.target.value })}
              aria-label="Subject"
            >
              {["agent", "workflow", "both"].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label>Why</Label>
            <Input
              value={form.rationale ?? ""}
              onChange={(e) => set({ rationale: e.target.value })}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            onClick={() => save.mutate()}
            disabled={save.isPending || !form.title.trim() || !form.body.trim()}
          >
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function GuidancePanel() {
  const qc = useQueryClient();
  const vocab = useQuery({
    queryKey: ["knowledge", "vocabulary"],
    queryFn: knowledgeApi.vocabulary,
    staleTime: 300_000,
  });
  const [status, setStatusFilter] = useState("proposed");
  const [category, setCategory] = useState("");
  const items = useQuery({
    queryKey: ["knowledge", "items", { kind: "guidance", status, category }],
    queryFn: () =>
      knowledgeApi.items({
        kind: "guidance",
        ...(status ? { status } : {}),
        ...(category ? { category } : {}),
      }),
  });
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [editing, setEditing] = useState<KnowledgeItem | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  useEffect(() => setSelected(new Set()), [status, category]);

  const bulk = useMutation({
    mutationFn: (s: string) => knowledgeApi.setStatus([...selected], s),
    onSuccess: (r, s) => {
      toast.success(`${r.updated} item(s) ${STATUS_LABEL[s]?.toLowerCase() ?? s}`);
      setSelected(new Set());
      void qc.invalidateQueries({ queryKey: ["knowledge"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => knowledgeApi.remove(id),
    onSuccess: () => {
      toast.success("Deleted");
      void qc.invalidateQueries({ queryKey: ["knowledge"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const categories = vocab.data?.guidance_categories ?? [];
  const list = items.data?.items ?? [];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          className={SELECT}
          value={status}
          onChange={(e) => setStatusFilter(e.target.value)}
          aria-label="Status"
        >
          <option value="">Every status</option>
          {Object.entries(STATUS_LABEL).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <select
          className={SELECT}
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          aria-label="Category"
        >
          <option value="">Every category</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c.replace(/_/g, " ")}
            </option>
          ))}
        </select>
        <div className="ml-auto flex gap-1.5">
          {selected.size > 0 && (
            <>
              <Button size="sm" variant="outline" onClick={() => bulk.mutate("active")}>
                <Check /> Approve {selected.size}
              </Button>
              <Button size="sm" variant="outline" onClick={() => bulk.mutate("retired")}>
                Retire
              </Button>
            </>
          )}
          <Button
            size="sm"
            onClick={() => {
              setEditing(null);
              setEditorOpen(true);
            }}
          >
            <Plus /> New guidance
          </Button>
        </div>
      </div>
      {items.isLoading ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : list.length ? (
        <ul className="space-y-1.5">
          {list.map((it) => (
            <li key={it.id} className="rounded-lg border border-border bg-card/40 p-3">
              <div className="flex items-start gap-2">
                <Checkbox
                  className="mt-1"
                  checked={selected.has(it.id)}
                  onCheckedChange={(v) =>
                    setSelected((s) => {
                      const n = new Set(s);
                      if (v === true) n.add(it.id);
                      else n.delete(it.id);
                      return n;
                    })
                  }
                />
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StrengthPill strength={it.strength} />
                    {it.category && (
                      <span className="text-[10px] text-muted-foreground">
                        {it.category.replace(/_/g, " ")}
                      </span>
                    )}
                    <span className="text-[10px] text-muted-foreground">
                      · {STATUS_LABEL[it.status] ?? it.status}
                    </span>
                    {it.stats && it.stats.used > 0 && (
                      <span className="text-[10px] text-muted-foreground">
                        · used {it.stats.used}× ({it.stats.rolled_back_builds} rolled back)
                      </span>
                    )}
                  </div>
                  <p className="text-sm font-medium">{it.title}</p>
                  <Markdown className="text-xs text-muted-foreground">{it.body}</Markdown>
                </div>
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  onClick={() => {
                    setEditing(it);
                    setEditorOpen(true);
                  }}
                  aria-label="Edit"
                >
                  <Pencil />
                </Button>
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  onClick={() => remove.mutate(it.id)}
                  aria-label="Delete"
                >
                  <Trash2 />
                </Button>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">No guidance here.</p>
      )}
      <ItemEditorDialog
        open={editorOpen}
        onOpenChange={setEditorOpen}
        item={editing}
        categories={categories}
      />
    </div>
  );
}
