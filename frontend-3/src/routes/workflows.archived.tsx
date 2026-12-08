/** `/workflows/archived`: archived workflows — restore, or delete for good (singly or in bulk; the backend's delete rules apply). */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Archive, ChevronLeft, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi, type WorkflowListItem } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { WorkflowCard } from "@/components/workflows/WorkflowCard";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import { PROVIDER } from "@/lib/provider";
import { applySort, standardSorts, useSortKey } from "@/lib/sorting";

export const Route = createFileRoute("/workflows/archived")({
  head: () => ({ meta: [{ title: "Archived workflows — Agentic AI Design Patterns" }] }),
  component: ArchivedWorkflowsPage,
});

const SORTS = standardSorts<WorkflowListItem>(
  (w) => w.name,
  (w) => w.created_at,
);
const getId = (w: WorkflowListItem) => w.name;
const always = () => true;

function ArchivedWorkflowsPage() {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canDelete = allowed("DELETE", "/api/workflows/x");
  const q = useQuery({ queryKey: QK.workflows(true), queryFn: () => workflowsApi.list(true) });
  const [text, setText] = useState("");
  const [sort, setSort] = useSortKey("workflows-archived");
  const list = useMemo(() => {
    const t = text.trim().toLowerCase();
    const archived = (q.data ?? []).filter(
      (w) =>
        w.archived &&
        (!t || w.name.toLowerCase().includes(t) || (w.description ?? "").toLowerCase().includes(t)),
    );
    return applySort(archived, SORTS, sort);
  }, [q.data, text, sort]);
  const selection = useBulkSelection(list, getId, always, getId, canDelete);
  const bulk = useBulkDelete({
    noun: "workflow",
    deleteOne: workflowsApi.remove,
    invalidate: [["workflows"]],
    selection,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["workflows"] });
  const restore = useMutation({
    mutationFn: (name: string) => workflowsApi.unarchive(name),
    onSuccess: async (r) => {
      toast.success("Workflow restored.");
      if (r.warning) toast.warning(r.warning);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (name: string) => workflowsApi.remove(name),
    onSuccess: async (_r, name) => {
      toast.success(`${name} deleted.`);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-5">
      <Link
        to="/workflows"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Workflows
      </Link>
      <PageHeader
        title="Archived workflows"
        description={`Archived workflows cannot run and are no longer registered with the ${PROVIDER.worker}. Restore one to use it again, or delete it — here and in the workflow registry too.`}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Search archived workflows"
              className="h-8 w-64 pl-8"
            />
          </div>
          <BulkActionBar
            selection={selection}
            noun="workflow"
            onDelete={bulk.run}
            deleting={bulk.running}
          />
        </div>
        <SortSelect options={SORTS} value={sort} onChange={setSort} />
      </div>
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Archive />}
          title={text ? "No archived workflow matches" : "Nothing archived"}
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((w) => (
            <SelectableItem key={w.name} selection={selection} id={w.name} item={w}>
              <WorkflowCard
                workflow={w}
                className="h-full"
                onUnarchive={() => restore.mutate(w.name)}
                footer={
                  canDelete && (
                    <button
                      type="button"
                      className="absolute right-2 bottom-2 z-10 inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-red-300"
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (
                          window.confirm(
                            `Delete ${w.name} for good? It is removed here and in the workflow registry too.`,
                          )
                        )
                          remove.mutate(w.name);
                      }}
                    >
                      <Trash2 className="h-3.5 w-3.5" /> Delete
                    </button>
                  )
                }
              />
            </SelectableItem>
          ))}
        </div>
      )}
    </div>
  );
}
