/** The Catalog's Annotations view: every annotation (subject → predicate → concept) as filterable rows, with single and bulk removal. */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { ontologyApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { BulkActionBar, RowCheckbox } from "@/components/shared/BulkSelection";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import type { AnnotationRow } from "@/types";

export interface AnnotationTableRow extends AnnotationRow {
  key: string;
  conceptLabel: string;
}

/** Flattens the response into keyed rows with concept labels. */
export function asRows(rows: AnnotationRow[], labels: Map<string, string>): AnnotationTableRow[] {
  return rows.map((r) => ({
    ...r,
    key: `${r.subject_type}|${r.subject_id}|${r.predicate}|${r.concept_id}`,
    conceptLabel: labels.get(r.concept_id) ?? r.concept_label ?? r.concept_id,
  }));
}

const SELECT = "h-8 rounded-md border border-input bg-background px-2 text-sm";

function parseKey(key: string) {
  const [subject_type = "", subject_id = "", predicate = "", concept_id = ""] = key.split("|");
  return { subject_type, subject_id, predicate, concept_id };
}

export function AnnotationsTab() {
  const qc = useQueryClient();
  const [subjectType, setSubjectType] = useState("");
  const [predicate, setPredicate] = useState("");
  const [q, setQ] = useState("");
  const filters = {
    ...(subjectType ? { subject_type: subjectType } : {}),
    ...(predicate ? { predicate } : {}),
    limit: 2000,
  };
  const list = useQuery({
    queryKey: QK.annotationsList(filters),
    queryFn: () => ontologyApi.annotationsList(filters),
  });
  const overview = useQuery({ queryKey: QK.ontology(), queryFn: ontologyApi.overview });
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts(""),
    queryFn: () => ontologyApi.concepts(),
  });
  const labels = useMemo(
    () => new Map((concepts.data ?? []).map((c) => [c.id, c.label])),
    [concepts.data],
  );
  const rows = useMemo(() => {
    const term = q.trim().toLowerCase();
    const all = asRows(list.data ?? [], labels);
    return term
      ? all.filter((r) =>
          `${r.subject_id} ${r.conceptLabel} ${r.concept_id}`.toLowerCase().includes(term),
        )
      : all;
  }, [list.data, labels, q]);
  const selection = useBulkSelection(
    rows,
    (r) => r.key,
    undefined,
    (r) => `${r.subject_id} → ${r.conceptLabel}`,
  );
  const bulk = useBulkDelete({
    noun: "annotation",
    deleteOne: (key) => ontologyApi.deleteAnnotation(parseKey(key)),
    invalidate: [QK.ontology()],
    selection,
  });
  const remove = useMutation({
    mutationFn: (r: AnnotationTableRow) => ontologyApi.deleteAnnotation(parseKey(r.key)),
    onSuccess: () => {
      toast.success("Annotation removed.");
      void qc.invalidateQueries({ queryKey: QK.ontology() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          className={SELECT}
          value={subjectType}
          onChange={(e) => setSubjectType(e.target.value)}
          aria-label="Subject type"
        >
          <option value="">All subjects</option>
          {(overview.data?.subject_types ?? []).map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <select
          className={SELECT}
          value={predicate}
          onChange={(e) => setPredicate(e.target.value)}
          aria-label="Predicate"
        >
          <option value="">All predicates</option>
          {(overview.data?.predicates ?? []).map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
        <Input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Filter by subject or concept"
          className="h-8 max-w-xs"
        />
        <span className="ml-auto text-xs text-muted-foreground">{rows.length} annotations</span>
      </div>
      <BulkActionBar
        selection={selection}
        noun="annotation"
        onDelete={bulk.run}
        deleting={bulk.running}
      />
      {list.isLoading ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading…
        </p>
      ) : list.error ? (
        <p className="text-sm text-red-400">{errorMessage(list.error)}</p>
      ) : (
        <div className="overflow-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/30 text-left text-xs text-muted-foreground">
              <tr>
                <th className="w-8 px-2 py-1.5" />
                <th className="px-2 py-1.5">Subject</th>
                <th className="px-2 py-1.5">Predicate</th>
                <th className="px-2 py-1.5">Concept</th>
                <th className="px-2 py-1.5">Source</th>
                <th className="w-10" />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className="border-t border-border">
                  <td className="px-2 py-1">
                    <RowCheckbox selection={selection} id={r.key} item={r} />
                  </td>
                  <td className="px-2 py-1">
                    <span className="text-xs text-muted-foreground">{r.subject_type}</span>{" "}
                    <span className="font-mono">{r.subject_id}</span>
                  </td>
                  <td className="px-2 py-1 font-mono text-xs">{r.predicate}</td>
                  <td className="px-2 py-1">{r.conceptLabel}</td>
                  <td className="px-2 py-1 text-xs text-muted-foreground">{r.source ?? ""}</td>
                  <td className="px-1">
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7"
                      aria-label="Remove"
                      onClick={() => remove.mutate(r)}
                    >
                      <Trash2 />
                    </Button>
                  </td>
                </tr>
              ))}
              {!rows.length && (
                <tr>
                  <td colSpan={6} className="p-6 text-center text-muted-foreground">
                    No annotations.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
