/** Edits which domains an agent or workflow belongs to (the `serves_domain` annotations). */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, X } from "lucide-react";
import { toast } from "sonner";

import { ontologyApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";

import { DomainCascadeSelect } from "./DomainCascadeSelect";
import { breadcrumb, buildDomainTree } from "./domainTree";

const PREDICATE = "serves_domain";

export function DomainClassificationEditor({
  subjectType,
  subjectId,
}: {
  subjectType: string;
  subjectId: string;
}) {
  const qc = useQueryClient();
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts("domain"),
    queryFn: () => ontologyApi.concepts("domain"),
  });
  const current = useQuery({
    queryKey: QK.annotations(subjectType, subjectId),
    queryFn: () => ontologyApi.annotations(subjectType, subjectId),
  });
  const tree = useMemo(() => buildDomainTree(concepts.data ?? []), [concepts.data]);
  const [ids, setIds] = useState<string[]>([]);
  const [pick, setPick] = useState<string | null>(null);
  useEffect(() => {
    setIds(current.data?.[PREDICATE] ?? []);
  }, [current.data]);
  const save = useMutation({
    mutationFn: () =>
      ontologyApi.setAnnotations({
        subject_type: subjectType,
        subject_id: subjectId,
        predicate: PREDICATE,
        concept_ids: ids,
      }),
    onSuccess: () => {
      toast.success("Domains saved.");
      void qc.invalidateQueries({ queryKey: QK.ontology() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (concepts.isLoading || current.isLoading)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading…
      </p>
    );
  const dirty =
    JSON.stringify([...ids].sort()) !==
    JSON.stringify([...(current.data?.[PREDICATE] ?? [])].sort());
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1.5">
        {ids.length ? (
          ids.map((id) => (
            <span
              key={id}
              className="flex items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-xs"
            >
              {breadcrumb(tree, id)
                .map((c) => c.label)
                .join(" › ") || id}
              <button
                type="button"
                aria-label="Remove"
                onClick={() => setIds(ids.filter((x) => x !== id))}
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))
        ) : (
          <p className="text-xs text-muted-foreground">Not classified under any domain.</p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <DomainCascadeSelect tree={tree} value={pick} onChange={setPick} />
        <Button
          size="sm"
          variant="outline"
          disabled={!pick || ids.includes(pick)}
          onClick={() => {
            if (pick) setIds([...ids, pick]);
            setPick(null);
          }}
        >
          <Plus /> Add
        </Button>
      </div>
      <div className="flex justify-end">
        <Button size="sm" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending && <Loader2 className="animate-spin" />} Save
        </Button>
      </div>
    </div>
  );
}
