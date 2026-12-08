/**
 * Editing the controlled vocabulary: schemes and concepts (CRUD), with usage counts and bulk delete.
 * Groups start folded when showing everything, so the page opens short; only concepts in expanded
 * groups can be selected. Deleting a concept cascades to its descendants and all their annotations,
 * which also leave the Neo4j mirror. Closed schemes (agent_type, agent_pattern) refuse edits on the
 * server.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Loader2, Lock, Pencil, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { ontologyApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { BulkActionBar, RowCheckbox } from "@/components/shared/BulkSelection";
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
import type { Concept, ConceptScheme } from "@/types";

const SELECT = "h-8 rounded-md border border-input bg-background px-2 text-sm";

function SchemeForm({
  open,
  onOpenChange,
  scheme,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  scheme?: ConceptScheme | null;
}) {
  const qc = useQueryClient();
  const [id, setId] = useState("");
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  useEffect(() => {
    if (!open) return;
    setId(scheme?.id ?? "");
    setLabel(scheme?.label ?? "");
    setDescription(scheme?.description ?? "");
  }, [open, scheme]);
  const save = useMutation({
    mutationFn: () =>
      scheme
        ? ontologyApi.updateScheme(scheme.id, { label, description })
        : ontologyApi.createScheme({ id: id.trim(), label, description }),
    onSuccess: () => {
      toast.success(scheme ? "Scheme updated." : "Scheme created.");
      void qc.invalidateQueries({ queryKey: QK.ontology() });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{scheme ? "Edit scheme" : "New scheme"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          {!scheme && (
            <div className="space-y-1.5">
              <Label>Id</Label>
              <Input
                value={id}
                onChange={(e) => setId(e.target.value)}
                className="font-mono"
                placeholder="risk_area"
              />
            </div>
          )}
          <div className="space-y-1.5">
            <Label>Label</Label>
            <Input value={label} onChange={(e) => setLabel(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label>Description</Label>
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
            />
          </div>
        </div>
        <DialogFooter>
          <Button
            onClick={() => save.mutate()}
            disabled={!label.trim() || (!scheme && !id.trim()) || save.isPending}
          >
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ConceptForm({
  open,
  onOpenChange,
  concept,
  schemeId,
  concepts,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  concept?: Concept | null;
  schemeId: string;
  concepts: Concept[];
}) {
  const qc = useQueryClient();
  const [id, setId] = useState("");
  const [label, setLabel] = useState("");
  const [parent, setParent] = useState("");
  const [definition, setDefinition] = useState("");
  const [synonyms, setSynonyms] = useState("");
  useEffect(() => {
    if (!open) return;
    setId(concept?.id ?? "");
    setLabel(concept?.label ?? "");
    setParent(concept?.parent_id ?? "");
    setDefinition(concept?.definition ?? "");
    setSynonyms((concept?.synonyms ?? []).join(", "));
  }, [open, concept]);
  const syns = synonyms
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const save = useMutation({
    mutationFn: () =>
      concept
        ? ontologyApi.updateConcept(concept.id, {
            label,
            definition,
            synonyms: syns,
            ...(parent ? { parent_id: parent } : { clear_parent: true }),
          })
        : ontologyApi.createConcept({
            id: id.trim(),
            scheme_id: schemeId,
            label,
            parent_id: parent || null,
            definition,
            synonyms: syns,
          }),
    onSuccess: () => {
      toast.success(concept ? "Concept updated." : "Concept created.");
      void qc.invalidateQueries({ queryKey: QK.ontology() });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const parents = concepts.filter((c) => c.scheme_id === schemeId && c.id !== concept?.id);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{concept ? "Edit concept" : "New concept"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          {!concept && (
            <div className="space-y-1.5">
              <Label>Id</Label>
              <Input
                value={id}
                onChange={(e) => setId(e.target.value)}
                className="font-mono"
                placeholder={`${schemeId}.example`}
              />
            </div>
          )}
          <div className="space-y-1.5">
            <Label>Label</Label>
            <Input value={label} onChange={(e) => setLabel(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label>Parent</Label>
            <select
              className={`${SELECT} w-full`}
              value={parent}
              onChange={(e) => setParent(e.target.value)}
            >
              <option value="">(top level)</option>
              {parents.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label>Definition</Label>
            <Textarea value={definition} onChange={(e) => setDefinition(e.target.value)} rows={3} />
          </div>
          <div className="space-y-1.5">
            <Label>Synonyms (comma-separated)</Label>
            <Input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button
            onClick={() => save.mutate()}
            disabled={!label.trim() || (!concept && !id.trim()) || save.isPending}
          >
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function SchemeRow({
  scheme,
  count,
  onEdit,
  onDelete,
}: {
  scheme: ConceptScheme;
  count: number;
  onEdit: () => void;
  onDelete: () => void;
}) {
  return (
    <div className="flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm">
      <span className="font-medium">{scheme.label}</span>
      <span className="font-mono text-xs text-muted-foreground">{scheme.id}</span>
      {scheme.closed && (
        <Lock className="h-3.5 w-3.5 text-muted-foreground" aria-label="Closed scheme" />
      )}
      <span className="ml-auto text-xs text-muted-foreground">{count} concepts</span>
      {!scheme.closed && (
        <>
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            aria-label="Edit"
            onClick={onEdit}
          >
            <Pencil />
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            aria-label="Delete"
            onClick={onDelete}
          >
            <Trash2 />
          </Button>
        </>
      )}
    </div>
  );
}

function ConceptRow({
  concept,
  depth,
  hasKids,
  open,
  onToggle,
  onEdit,
  onDelete,
  closed,
  check,
}: {
  concept: Concept;
  depth: number;
  hasKids: boolean;
  open: boolean;
  onToggle: () => void;
  onEdit: () => void;
  onDelete: () => void;
  closed: boolean;
  check: React.ReactNode;
}) {
  const usage = useQuery({
    queryKey: QK.ontologyUsage(concept.id),
    queryFn: () => ontologyApi.usage(concept.id),
    staleTime: 60_000,
  });
  return (
    <div
      className="flex items-center gap-2 border-b border-border/50 px-2 py-1 text-sm"
      style={{ paddingLeft: 8 + depth * 16 }}
    >
      {check}
      {hasKids ? (
        <button type="button" onClick={onToggle} aria-label={open ? "Collapse" : "Expand"}>
          {open ? (
            <ChevronDown className="h-3.5 w-3.5" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" />
          )}
        </button>
      ) : (
        <span className="w-3.5" />
      )}
      <span className="truncate">{concept.label}</span>
      <span className="truncate font-mono text-[11px] text-muted-foreground">{concept.id}</span>
      {concept.level_name && (
        <span className="rounded border border-border px-1 text-[10px] text-muted-foreground">
          {concept.level_name}
        </span>
      )}
      <span className="ml-auto text-[11px] text-muted-foreground tabular-nums">
        {usage.data ? `${usage.data.annotations} tags` : ""}
      </span>
      {!closed && (
        <>
          <Button
            size="icon"
            variant="ghost"
            className="h-6 w-6"
            aria-label="Edit"
            onClick={onEdit}
          >
            <Pencil />
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className="h-6 w-6"
            aria-label="Delete"
            onClick={onDelete}
          >
            <Trash2 />
          </Button>
        </>
      )}
    </div>
  );
}

export function VocabularyTab() {
  const qc = useQueryClient();
  const schemes = useQuery({ queryKey: QK.ontologySchemes(), queryFn: ontologyApi.schemes });
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts(""),
    queryFn: () => ontologyApi.concepts(),
  });
  const [scheme, setScheme] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const [schemeForm, setSchemeForm] = useState<{ scheme: ConceptScheme | null } | null>(null);
  const [conceptForm, setConceptForm] = useState<{
    concept: Concept | null;
    schemeId: string;
  } | null>(null);

  const all = useMemo(() => concepts.data ?? [], [concepts.data]);
  const closed = useMemo(
    () => new Set((schemes.data ?? []).filter((s) => s.closed).map((s) => s.id)),
    [schemes.data],
  );
  const counts = useMemo(() => {
    const m = new Map<string, number>();
    for (const c of all) m.set(c.scheme_id, (m.get(c.scheme_id) ?? 0) + 1);
    return m;
  }, [all]);
  const shown = useMemo(() => {
    const term = q.trim().toLowerCase();
    return all.filter(
      (c) =>
        (!scheme || c.scheme_id === scheme) &&
        (!term || `${c.label} ${c.id}`.toLowerCase().includes(term)),
    );
  }, [all, scheme, q]);
  const children = useMemo(() => {
    const ids = new Set(shown.map((c) => c.id));
    const m = new Map<string | null, Concept[]>();
    for (const c of shown) {
      const p = c.parent_id && ids.has(c.parent_id) ? c.parent_id : null;
      m.set(p, [...(m.get(p) ?? []), c]);
    }
    return m;
  }, [shown]);
  // Showing everything (no scheme, no search): groups start folded.
  const folded = !scheme && !q.trim();
  const visible = useMemo(() => {
    const out: Array<{ c: Concept; depth: number }> = [];
    const walk = (c: Concept, depth: number) => {
      out.push({ c, depth });
      if (!folded || open.has(c.id)) for (const k of children.get(c.id) ?? []) walk(k, depth + 1);
    };
    for (const r of children.get(null) ?? []) walk(r, 0);
    return out;
  }, [children, open, folded]);
  const selection = useBulkSelection(
    visible.map((v) => v.c),
    (c) => c.id,
    (c) => !closed.has(c.scheme_id),
    (c) => c.label,
  );
  const bulk = useBulkDelete({
    noun: "concept",
    deleteOne: (id) => ontologyApi.deleteConcept(id, true),
    invalidate: [QK.ontology()],
    selection,
  });
  const delScheme = useMutation({
    mutationFn: (s: ConceptScheme) => ontologyApi.deleteScheme(s.id, true),
    onSuccess: () => {
      toast.success("Scheme deleted.");
      void qc.invalidateQueries({ queryKey: QK.ontology() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const delConcept = useMutation({
    mutationFn: (c: Concept) => ontologyApi.deleteConcept(c.id, true),
    onSuccess: () => {
      toast.success("Concept deleted.");
      void qc.invalidateQueries({ queryKey: QK.ontology() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const toggle = (id: string) =>
    setOpen((p) => {
      const n = new Set(p);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  if (schemes.isLoading || concepts.isLoading)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading the vocabulary…
      </p>
    );

  return (
    <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <p className="text-sm font-semibold">Schemes</p>
          <Button size="sm" variant="outline" onClick={() => setSchemeForm({ scheme: null })}>
            <Plus /> Scheme
          </Button>
        </div>
        {(schemes.data ?? []).map((s) => (
          <SchemeRow
            key={s.id}
            scheme={s}
            count={counts.get(s.id) ?? 0}
            onEdit={() => setSchemeForm({ scheme: s })}
            onDelete={() => {
              if (window.confirm(`Delete the scheme "${s.label}" and all its concepts?`))
                delScheme.mutate(s);
            }}
          />
        ))}
      </div>
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <select
            className={SELECT}
            value={scheme}
            onChange={(e) => setScheme(e.target.value)}
            aria-label="Scheme"
          >
            <option value="">All schemes</option>
            {(schemes.data ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search concepts"
            className="h-8 max-w-xs"
          />
          <Button
            size="sm"
            variant="outline"
            className="ml-auto"
            disabled={!scheme || closed.has(scheme)}
            onClick={() => setConceptForm({ concept: null, schemeId: scheme })}
          >
            <Plus /> Concept
          </Button>
        </div>
        <BulkActionBar
          selection={selection}
          noun="concept"
          onDelete={bulk.run}
          deleting={bulk.running}
        />
        <div className="max-h-[65vh] overflow-auto rounded-lg border border-border">
          {visible.map(({ c, depth }) => (
            <ConceptRow
              key={c.id}
              concept={c}
              depth={depth}
              hasKids={!!children.get(c.id)?.length}
              open={!folded || open.has(c.id)}
              onToggle={() => toggle(c.id)}
              closed={closed.has(c.scheme_id)}
              onEdit={() => setConceptForm({ concept: c, schemeId: c.scheme_id })}
              onDelete={() => {
                if (window.confirm(`Delete "${c.label}", its descendants and their annotations?`))
                  delConcept.mutate(c);
              }}
              check={
                selection.canSelect(c) ? (
                  <RowCheckbox selection={selection} id={c.id} item={c} />
                ) : (
                  <span className="w-4" />
                )
              }
            />
          ))}
          {!visible.length && (
            <p className="p-6 text-center text-sm text-muted-foreground">No concepts.</p>
          )}
        </div>
      </div>
      <SchemeForm
        open={!!schemeForm}
        onOpenChange={(o) => !o && setSchemeForm(null)}
        scheme={schemeForm?.scheme ?? null}
      />
      <ConceptForm
        open={!!conceptForm}
        onOpenChange={(o) => !o && setConceptForm(null)}
        concept={conceptForm?.concept ?? null}
        schemeId={conceptForm?.schemeId ?? ""}
        concepts={all}
      />
    </div>
  );
}
