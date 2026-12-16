/**
 * One industry item's card, the create/edit dialog and the "where it was used" dialog. Inherited
 * items (from a broader node) have a dashed border. The dialog's form resets whenever it opens.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  Check,
  ChevronDown,
  ChevronRight,
  History,
  Loader2,
  Pencil,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { industryApi, type IndustryItem, type IndustryItemInput } from "@/api/industry";
import { QK } from "@/api/queryKeys";
import { Markdown } from "@/components/chat/Markdown";
import { CreatedAt } from "@/components/shared/CreatedAt";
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
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import {
  CATEGORY,
  CATEGORY_ORDER,
  FORCE,
  FORCE_ORDER,
  forceOf,
  RELATION,
  SELECT_CLASS,
  STATUS_LABEL,
  STATUS_TONE,
} from "./labels";
import { NodeSelect, type TreeIndex } from "./IndustryTree";

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: QK.industry() });
}

export function IndustryItemCard({
  item,
  checked,
  onCheck,
  onEdit,
  onUsage,
}: {
  item: IndustryItem;
  checked: boolean;
  onCheck: (v: boolean) => void;
  onEdit: () => void;
  onUsage: () => void;
}) {
  const [open, setOpen] = useState(false);
  const invalidate = useInvalidate();
  const status = useMutation({
    mutationFn: (s: string) => industryApi.setStatus([item.id], s),
    onSuccess: () => void invalidate(),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => industryApi.remove(item.id),
    onSuccess: () => {
      toast.success("Deleted");
      void invalidate();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const force = FORCE[forceOf(item.strength)]!;
  const cat = item.category ? CATEGORY[item.category] : undefined;
  const rel = item.relation ? RELATION[item.relation] : undefined;
  return (
    <div
      className={cn(
        "rounded-lg border bg-card/50 p-3",
        item.relation === "inherited" ? "border-dashed border-border" : "border-border",
      )}
    >
      <div className="flex items-start gap-2">
        <Checkbox
          checked={checked}
          onCheckedChange={(v) => onCheck(v === true)}
          className="mt-1"
          aria-label="Select"
        />
        <button
          type="button"
          className="mt-0.5 text-muted-foreground"
          onClick={() => setOpen((o) => !o)}
          aria-label={open ? "Collapse" : "Expand"}
        >
          {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1">
            <span className={cn("rounded border px-1.5 text-[10px]", force.tone)}>
              {force.label}
            </span>
            {cat && <span className={cn("rounded px-1.5 text-[10px]", cat.tone)}>{cat.label}</span>}
            {item.jurisdiction && (
              <span className="rounded bg-muted px-1.5 text-[10px] text-muted-foreground">
                {item.jurisdiction}
              </span>
            )}
            {item.as_of && (
              <span className="text-[10px] text-muted-foreground">as of {item.as_of}</span>
            )}
            <span
              className={cn("rounded px-1.5 text-[10px]", STATUS_TONE[item.status] ?? "bg-muted")}
            >
              {STATUS_LABEL[item.status] ?? item.status}
            </span>
            {rel && <span className={cn("rounded px-1.5 text-[10px]", rel.tone)}>{rel.label}</span>}
          </div>
          <p className="text-sm font-medium">{item.title}</p>
          {item.path && (
            <p className="text-[11px] text-muted-foreground">
              {Array.isArray(item.path) ? item.path.join(" › ") : String(item.path)}
            </p>
          )}
        </div>
        <div className="flex shrink-0 gap-0.5">
          {item.status !== "active" && (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              title="Approve"
              onClick={() => status.mutate("active")}
            >
              <Check />
            </Button>
          )}
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            title="Where it was used"
            onClick={onUsage}
          >
            <History />
          </Button>
          <Button size="icon" variant="ghost" className="h-7 w-7" title="Edit" onClick={onEdit}>
            <Pencil />
          </Button>
          {item.status === "active" ? (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              title="Retire"
              onClick={() => status.mutate("retired")}
            >
              <Archive />
            </Button>
          ) : item.status !== "proposed" ? (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              title="Back to review"
              onClick={() => status.mutate("proposed")}
            >
              <RotateCcw />
            </Button>
          ) : null}
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            title="Delete"
            onClick={() => remove.mutate()}
          >
            <Trash2 />
          </Button>
        </div>
      </div>
      {open && (
        <div className="mt-2 space-y-2 border-t border-border pt-2 pl-12 text-sm">
          <Markdown>{item.body}</Markdown>
          {item.source_title && (
            <p className="text-[11px] text-muted-foreground">
              From {item.source_title}
              {item.source_page ? `, page ${item.source_page}` : ""}
            </p>
          )}
          <div className="flex flex-wrap gap-3 text-[11px] text-muted-foreground">
            {typeof item.confidence === "number" && (
              <span>confidence {Math.round(item.confidence * 100)}%</span>
            )}
            {(item.helpful || item.unhelpful) && (
              <span>
                used: {item.helpful ?? 0} helpful · {item.unhelpful ?? 0} not
              </span>
            )}
            {item.tags?.length ? <span>tags: {item.tags.join(", ")}</span> : null}
            <CreatedAt value={item.created_at} />
          </div>
          {item.rationale && (
            <p className="text-[11px] text-muted-foreground">Why: {item.rationale}</p>
          )}
        </div>
      )}
    </div>
  );
}

export function IndustryItemDialog({
  open,
  onOpenChange,
  index,
  item,
  defaultNode,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  index: TreeIndex;
  item?: IndustryItem | null | undefined;
  defaultNode?: string | null | undefined;
}) {
  const invalidate = useInvalidate();
  const [node, setNode] = useState<string | null>(null);
  const [category, setCategory] = useState("regulation");
  const [strength, setStrength] = useState("must");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [asOf, setAsOf] = useState("");
  const [tags, setTags] = useState("");
  useEffect(() => {
    if (!open) return;
    setNode(item?.concept_id ?? defaultNode ?? null);
    setCategory(item?.category ?? "regulation");
    setStrength(forceOf(item?.strength));
    setTitle(item?.title ?? "");
    setBody(item?.body ?? "");
    setJurisdiction(item?.jurisdiction ?? "");
    setAsOf(item?.as_of ?? "");
    setTags((item?.tags ?? []).join(", "));
  }, [open, item, defaultNode]);

  const save = useMutation({
    mutationFn: () => {
      const input: IndustryItemInput = {
        concept_id: node ?? "",
        category,
        strength,
        title: title.trim(),
        body: body.trim(),
        jurisdiction: jurisdiction.trim() || null,
        as_of: asOf.trim() || null,
        tags: tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
      };
      return item ? industryApi.update(item.id, input) : industryApi.create(input);
    },
    onSuccess: () => {
      toast.success(item ? "Saved" : "Item added");
      void invalidate();
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{item ? "Edit item" : "New industry item"}</DialogTitle>
          <DialogDescription>
            A fact plans and generated code in this part of the industry must take into account.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Applies to</Label>
            <NodeSelect index={index} value={node} onChange={setNode} />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Category</Label>
              <select
                className={cn(SELECT_CLASS, "w-full")}
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                {CATEGORY_ORDER.map((c) => (
                  <option key={c} value={c}>
                    {CATEGORY[c]!.label}
                  </option>
                ))}
              </select>
              <p className="text-[11px] text-muted-foreground">{CATEGORY[category]?.hint}</p>
            </div>
            <div className="space-y-1.5">
              <Label>Force</Label>
              <select
                className={cn(SELECT_CLASS, "w-full")}
                value={strength}
                onChange={(e) => setStrength(e.target.value)}
              >
                {FORCE_ORDER.map((f) => (
                  <option key={f} value={f}>
                    {FORCE[f]!.label}
                  </option>
                ))}
              </select>
              <p className="text-[11px] text-muted-foreground">{FORCE[strength]?.hint}</p>
            </div>
          </div>
          <div className="space-y-1.5">
            <Label>Title</Label>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label>Body (Markdown)</Label>
            <Textarea rows={6} value={body} onChange={(e) => setBody(e.target.value)} />
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="space-y-1.5">
              <Label>Jurisdiction</Label>
              <Input
                value={jurisdiction}
                onChange={(e) => setJurisdiction(e.target.value)}
                placeholder="global"
              />
            </div>
            <div className="space-y-1.5">
              <Label>As of</Label>
              <Input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label>Tags</Label>
              <Input
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                placeholder="comma, separated"
              />
            </div>
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            onClick={() => save.mutate()}
            disabled={save.isPending || !node || !title.trim() || !body.trim()}
          >
            {save.isPending && <Loader2 className="animate-spin" />} {item ? "Save" : "Add item"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function IndustryUsageDialog({
  item,
  onOpenChange,
}: {
  item: IndustryItem | null;
  onOpenChange: (open: boolean) => void;
}) {
  const q = useQuery({
    queryKey: QK.industryUsage(String(item?.id ?? "")),
    queryFn: () => industryApi.usage(item!.id),
    enabled: !!item,
  });
  return (
    <Dialog open={!!item} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[80vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Where it was used</DialogTitle>
          <DialogDescription>{item?.title}</DialogDescription>
        </DialogHeader>
        {q.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : q.data?.usage.length ? (
          <div className="custom-scrollbar overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-left text-muted-foreground">
                <tr>
                  <th className="py-1">Subject</th>
                  <th>Layer</th>
                  <th>How</th>
                  <th>When</th>
                </tr>
              </thead>
              <tbody>
                {q.data.usage.map((u) => (
                  <tr key={u.id} className="border-t border-border">
                    <td className="py-1.5">
                      {u.subject_type} ·{" "}
                      <span className="font-mono">{u.subject_name || u.subject_id}</span>
                    </td>
                    <td>{u.layer}</td>
                    <td>{u.how}</td>
                    <td>
                      <CreatedAt value={u.created_at} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Not used by any build yet.</p>
        )}
      </DialogContent>
    </Dialog>
  );
}
