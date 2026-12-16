/**
 * Build guidance: the best practices the orchestrator follows when it designs agents and
 * workflows. Distilled items (and proposals from `app/learning`) arrive as "proposed" and reach
 * builds only once approved here.
 */
import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Pencil, Plus, Trash2, X } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import {
  knowledgeApi,
  type KnowledgeItem,
  type KnowledgeItemInput,
  type KnowledgeVocabulary,
} from "@/api/knowledge";
import { Markdown } from "@/components/chat/Markdown";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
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
const SELECT_FULL = "h-9 w-full rounded-md border border-input bg-background px-2 text-sm";

const SUBJECT_LABEL: Record<string, string> = {
  both: "agents and workflows",
  agent: "agents",
  workflow: "workflows",
};
const AUDIENCE_LABEL: Record<string, string> = {
  builder: "read by the builder",
  both: "builder and built agents",
  runtime: "built agents only",
};

function advancedJson(item: KnowledgeItem | null): string {
  return JSON.stringify(
    { conditions: item?.conditions ?? [], effect: item?.effect ?? {} },
    null,
    2,
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

function ItemEditorDialog({
  open,
  onOpenChange,
  item,
  categories,
  vocabulary,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  item: KnowledgeItem | null;
  categories: string[];
  vocabulary: KnowledgeVocabulary | undefined;
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState<KnowledgeItemInput>({ title: "", body: "" });
  const [advanced, setAdvanced] = useState(() => advancedJson(null));
  useEffect(() => {
    if (!open) return;
    setForm(
      item
        ? {
            title: item.title,
            body: item.body,
            category: item.category,
            strength: item.strength,
            audience: item.audience,
            subject: item.subject,
            concept_id: item.concept_id ?? null,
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
            concept_id: null,
            status: "active",
          },
    );
    setAdvanced(advancedJson(item));
  }, [open, item, categories]);
  const save = useMutation({
    mutationFn: () => {
      let extra: Pick<KnowledgeItemInput, "conditions" | "effect">;
      try {
        const parsed = JSON.parse(advanced || "{}") as Record<string, unknown>;
        extra = {
          conditions: Array.isArray(parsed["conditions"])
            ? (parsed["conditions"] as Array<Record<string, unknown>>)
            : [],
          effect:
            parsed["effect"] && typeof parsed["effect"] === "object"
              ? (parsed["effect"] as Record<string, unknown>)
              : {},
        };
      } catch {
        throw new Error("Conditions and effect must be valid JSON.");
      }
      const body = { ...form, ...extra };
      return item ? knowledgeApi.update(item.id, body) : knowledgeApi.create(body);
    },
    onSuccess: () => {
      toast.success(item ? "Guidance updated" : "Guidance added");
      void qc.invalidateQueries({ queryKey: ["knowledge"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const set = (patch: Partial<KnowledgeItemInput>) => setForm((f) => ({ ...f, ...patch }));
  const strengths = vocabulary?.strengths?.length
    ? vocabulary.strengths
    : ["must", "should", "may", "avoid"];
  const conditionKeys = Object.keys((vocabulary?.["conditions"] as object | undefined) ?? {});
  const effectKeys = Object.keys((vocabulary?.["effects"] as object | undefined) ?? {});
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{item ? `Edit guidance #${item.id}` : "New guidance"}</DialogTitle>
          <DialogDescription>
            One short, self-contained practice. Strength decides how firmly builds follow it; an
            effect lets the agent-type decision apply it without asking the model.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <Field label="Title">
            <Input
              value={form.title}
              onChange={(e) => set({ title: e.target.value })}
              placeholder="Title (12 words or fewer)"
            />
          </Field>
          <Field label="Guidance (Markdown)">
            <Textarea
              rows={8}
              value={form.body}
              onChange={(e) => set({ body: e.target.value })}
              placeholder="What to do, in one to three sentences."
              className="max-h-[60vh] min-h-32 resize-y"
            />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Category">
              <select
                className={SELECT_FULL}
                value={form.category ?? ""}
                onChange={(e) => set({ category: e.target.value })}
              >
                {categories.map((c) => (
                  <option key={c} value={c}>
                    {c.replace(/_/g, " ")}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Strength">
              <select
                className={SELECT_FULL}
                value={form.strength ?? "should"}
                onChange={(e) => set({ strength: e.target.value })}
              >
                {strengths.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </Field>
            <Field label="Applies to">
              <select
                className={SELECT_FULL}
                value={form.subject ?? "both"}
                onChange={(e) => set({ subject: e.target.value })}
              >
                {Object.entries(SUBJECT_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Audience">
              <select
                className={SELECT_FULL}
                value={form.audience ?? "builder"}
                onChange={(e) => set({ audience: e.target.value })}
              >
                {Object.entries(AUDIENCE_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <Field label="Domain (catalog node)">
            <Input
              value={form.concept_id ?? ""}
              onChange={(e) => set({ concept_id: e.target.value.trim() || null })}
              placeholder="e.g. domain.customer_support (blank: applies everywhere)"
              className="font-mono text-xs"
            />
          </Field>
          <Field label="Why (optional)">
            <Textarea
              rows={2}
              value={form.rationale ?? ""}
              onChange={(e) => set({ rationale: e.target.value })}
              className="min-h-16 resize-y"
            />
          </Field>
          <details className="rounded-lg border border-border bg-muted/20 p-3">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
              Conditions and effect (JSON)
            </summary>
            <Textarea
              rows={6}
              value={advanced}
              onChange={(e) => setAdvanced(e.target.value)}
              spellCheck={false}
              className="mt-2 font-mono text-xs"
            />
            {(conditionKeys.length > 0 || effectKeys.length > 0) && (
              <p className="mt-1.5 text-[11px] leading-relaxed [overflow-wrap:anywhere] text-muted-foreground">
                Attributes: {conditionKeys.join(", ")}. Effects: {effectKeys.join(", ")}.
              </p>
            )}
          </details>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            <X /> Cancel
          </Button>
          <Button
            onClick={() => save.mutate()}
            disabled={save.isPending || !form.title.trim() || !form.body.trim()}
          >
            {save.isPending ? <Loader2 className="animate-spin" /> : <Check />} Save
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
        vocabulary={vocab.data}
      />
    </div>
  );
}
