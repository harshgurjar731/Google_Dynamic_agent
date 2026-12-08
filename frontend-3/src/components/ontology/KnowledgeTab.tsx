/**
 * Industry knowledge entries filed against domain concepts: list, search, create, delete, a
 * retrieval rehearsal, and attaching the knowledge tool to agents.
 *
 * Built on `/api/knowledge/items` and `/api/knowledge/retrieve`: the ontology's own
 * `/ontology/knowledge` routes (`ontologyApi.knowledge`, `knowledgeSearch`, `createKnowledge`,
 * `deleteKnowledge`) were removed, as api/index.ts records.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, Search, Trash2, Wrench } from "lucide-react";
import { toast } from "sonner";

import { ontologyApi } from "@/api";
import { errorMessage } from "@/api/client";
import { knowledgeApi, type KnowledgeItem } from "@/api/knowledge";
import { QK } from "@/api/queryKeys";
import { BulkActionBar, RowCheckbox } from "@/components/shared/BulkSelection";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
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
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";

import { DomainCascadeSelect } from "./DomainCascadeSelect";
import { breadcrumb, buildDomainTree, type DomainTreeIndex } from "./domainTree";

const KEY = ["knowledge", "items", "ontology"];

function EntryCard({
  item,
  tree,
  check,
  onDelete,
}: {
  item: KnowledgeItem;
  tree: DomainTreeIndex;
  check: React.ReactNode;
  onDelete: () => void;
}) {
  const path = item.concept_id
    ? breadcrumb(tree, item.concept_id)
        .map((c) => c.label)
        .join(" › ")
    : "";
  return (
    <div className="flex gap-2 rounded-lg border border-border bg-card/60 p-3">
      {check}
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <p className="truncate font-medium">{item.title}</p>
          <span className="rounded border border-border px-1 text-[10px] text-muted-foreground">
            {item.kind}
          </span>
          <span className="rounded border border-border px-1 text-[10px] text-muted-foreground">
            {item.status}
          </span>
        </div>
        {path && <p className="text-[11px] text-muted-foreground">{path}</p>}
        <p className="mt-1 line-clamp-3 text-sm text-muted-foreground">{item.body}</p>
      </div>
      <Button
        size="icon"
        variant="ghost"
        className="h-7 w-7"
        aria-label="Delete"
        onClick={onDelete}
      >
        <Trash2 />
      </Button>
    </div>
  );
}

function CreateEntryDialog({
  open,
  onOpenChange,
  tree,
  defaultConcept,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  tree: DomainTreeIndex;
  defaultConcept: string | null;
}) {
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [concept, setConcept] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    setTitle("");
    setBody("");
    setConcept(defaultConcept);
  }, [open, defaultConcept]);
  const save = useMutation({
    mutationFn: () =>
      knowledgeApi.create({
        title: title.trim(),
        body: body.trim(),
        kind: "reference",
        concept_id: concept,
        status: "active",
      }),
    onSuccess: () => {
      toast.success("Knowledge entry saved.");
      void qc.invalidateQueries({ queryKey: ["knowledge"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>New knowledge entry</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Domain</Label>
            <DomainCascadeSelect tree={tree} value={concept} onChange={setConcept} />
          </div>
          <div className="space-y-1.5">
            <Label>Title</Label>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label>Body</Label>
            <Textarea value={body} onChange={(e) => setBody(e.target.value)} rows={6} />
          </div>
        </div>
        <DialogFooter>
          <Button
            onClick={() => save.mutate()}
            disabled={!title.trim() || !body.trim() || save.isPending}
          >
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RehearsalPanel({ concept }: { concept: string | null }) {
  const [goal, setGoal] = useState("");
  const run = useMutation({
    mutationFn: () =>
      knowledgeApi.retrieve({ goal: goal.trim(), ...(concept ? { concept_ids: [concept] } : {}) }),
  });
  const attach = useMutation({
    mutationFn: ontologyApi.attachKnowledgeTool,
    onSuccess: (r) =>
      toast.success(
        `Knowledge tool: ${String(r["attached"] ?? 0)} attached, ${String(r["unchanged"] ?? 0)} unchanged.`,
      ),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rendered = run.data?.rendered ?? {};
  return (
    <SectionCard
      title="Rehearse retrieval"
      description="What a build for this goal would be given."
      actions={
        <Button
          size="sm"
          variant="outline"
          onClick={() => attach.mutate()}
          disabled={attach.isPending}
        >
          {attach.isPending ? <Loader2 className="animate-spin" /> : <Wrench />} Attach knowledge
          tool to agents
        </Button>
      }
    >
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (goal.trim()) run.mutate();
        }}
      >
        <Input
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          placeholder="A goal to retrieve for"
        />
        <Button type="submit" disabled={!goal.trim() || run.isPending}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Search />} Retrieve
        </Button>
      </form>
      {run.error && <p className="mt-2 text-sm text-red-400">{errorMessage(run.error)}</p>}
      {run.data && (
        <div className="mt-3 space-y-2">
          <p className="text-xs text-muted-foreground">
            {run.data.items.length} items{run.data.embedding_used ? " · semantic" : " · keyword"}
          </p>
          {Object.entries(rendered).map(([view, text]) => (
            <div key={view}>
              <p className="text-xs font-semibold text-muted-foreground uppercase">{view}</p>
              <pre className="max-h-60 overflow-auto rounded border border-border bg-muted/30 p-2 font-mono text-[11px] whitespace-pre-wrap">
                {text}
              </pre>
            </div>
          ))}
        </div>
      )}
    </SectionCard>
  );
}

export function KnowledgeTab() {
  const qc = useQueryClient();
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts("domain"),
    queryFn: () => ontologyApi.concepts("domain"),
  });
  const tree = useMemo(() => buildDomainTree(concepts.data ?? []), [concepts.data]);
  const [concept, setConcept] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const items = useQuery({
    queryKey: [...KEY, concept],
    queryFn: () =>
      knowledgeApi
        .items({ ...(concept ? { concept_id: concept } : {}), limit: 500 })
        .then((r) => r.items),
  });
  const shown = useMemo(() => {
    const term = q.trim().toLowerCase();
    const list = items.data ?? [];
    return term ? list.filter((i) => `${i.title} ${i.body}`.toLowerCase().includes(term)) : list;
  }, [items.data, q]);
  const selection = useBulkSelection(
    shown,
    (i) => String(i.id),
    undefined,
    (i) => i.title,
  );
  const bulk = useBulkDelete({
    noun: "entry",
    deleteOne: (id) => knowledgeApi.remove(Number(id)),
    invalidate: [["knowledge"]],
    selection,
  });
  const remove = useMutation({
    mutationFn: (id: number) => knowledgeApi.remove(id),
    onSuccess: () => {
      toast.success("Entry deleted.");
      void qc.invalidateQueries({ queryKey: ["knowledge"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="grid gap-4 xl:grid-cols-[1fr_420px]">
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <DomainCascadeSelect tree={tree} value={concept} onChange={setConcept} />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search entries"
            className="h-8 max-w-xs"
          />
          <Button size="sm" className="ml-auto" onClick={() => setCreating(true)}>
            <Plus /> Entry
          </Button>
        </div>
        <BulkActionBar
          selection={selection}
          noun="entry"
          onDelete={bulk.run}
          deleting={bulk.running}
        />
        {items.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : items.error ? (
          <p className="text-sm text-red-400">{errorMessage(items.error)}</p>
        ) : shown.length ? (
          <div className="space-y-2">
            {shown.map((i) => (
              <EntryCard
                key={i.id}
                item={i}
                tree={tree}
                check={<RowCheckbox selection={selection} id={String(i.id)} item={i} />}
                onDelete={() => remove.mutate(i.id)}
              />
            ))}
          </div>
        ) : (
          <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            No knowledge entries here.
          </p>
        )}
      </div>
      <RehearsalPanel concept={concept} />
      <CreateEntryDialog
        open={creating}
        onOpenChange={setCreating}
        tree={tree}
        defaultConcept={concept}
      />
    </div>
  );
}
