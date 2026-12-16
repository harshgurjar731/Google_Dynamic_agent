/**
 * `/workflows`: the workflows list — domain filter, sort, bulk delete, publish, archive,
 * deployment packages, classification, run history and run-from-card. The annotations query is
 * keyed under ["ontology", "annotations"], so saving a classification refreshes the cards.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Archive, Plus, Workflow } from "lucide-react";
import { toast } from "sonner";

import { ontologyApi, workflowsApi, type WorkflowListItem } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { DomainFilterDropdown } from "@/components/ontology/DomainFilterDropdown";
import { buildDomainTree, expandedMatchSet, intersects } from "@/components/ontology/domainTree";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { DeployPackageModal } from "@/components/workflows/DeployPackageModal";
import { WorkflowHistoryPanel } from "@/components/workflows/HistoryPanel";
import { WorkflowCard } from "@/components/workflows/WorkflowCard";
import { WorkflowClassificationModal } from "@/components/workflows/WorkflowClassificationModal";
import { WorkflowExecutionModal } from "@/components/workflows/WorkflowExecutionModal";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import { PROVIDER } from "@/lib/provider";
import { applySort, standardSorts, useSortKey } from "@/lib/sorting";

export const Route = createFileRoute("/workflows/")({
  head: () => ({ meta: [{ title: "Workflows — Agentic AI Design Patterns" }] }),
  component: WorkflowsIndexPage,
});

const PREDICATE = "serves_domain";
const SORTS = standardSorts<WorkflowListItem>(
  (w) => w.name,
  (w) => w.created_at,
);
const getId = (w: WorkflowListItem) => w.name;
const always = () => true;

function WorkflowsIndexPage() {
  const qc = useQueryClient();
  const allowed = useAllowed();
  const canCreate = allowed("POST", "/api/workflows");
  const canDelete = allowed("DELETE", "/api/workflows/x");
  const q = useQuery({ queryKey: QK.workflows(false), queryFn: () => workflowsApi.list(false) });
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts("domain"),
    queryFn: () => ontologyApi.concepts("domain"),
    staleTime: 60_000,
  });
  const tree = useMemo(() => buildDomainTree(concepts.data ?? []), [concepts.data]);
  const items = useMemo(() => (q.data ?? []).filter((w) => !w.archived), [q.data]);
  const names = items.map((w) => w.name);
  const [domains, setDomains] = useState<string[]>([]);
  const annotations = useQuery({
    queryKey: ["ontology", "annotations", "workflow", "bulk", names],
    queryFn: () => ontologyApi.bulkAnnotations("workflow", names),
    enabled: names.length > 0 && domains.length > 0,
  });
  const [sort, setSort] = useSortKey("workflows");
  const [running, setRunning] = useState<string | null>(null);
  const [deploying, setDeploying] = useState<string | null>(null);
  const [classifying, setClassifying] = useState<string | null>(null);
  const [history, setHistory] = useState<string | null>(null);

  const list = useMemo(() => {
    let out = items;
    if (domains.length) {
      const match = expandedMatchSet(tree, domains);
      out = out.filter((w) => intersects(annotations.data?.[w.name]?.[PREDICATE] ?? [], match));
    }
    return applySort(out, SORTS, sort);
  }, [items, domains, tree, annotations.data, sort]);
  const selection = useBulkSelection(list, getId, always, getId, canDelete);
  const bulk = useBulkDelete({
    noun: "workflow",
    deleteOne: workflowsApi.remove,
    invalidate: [["workflows"]],
    selection,
  });

  const refresh = () => qc.invalidateQueries({ queryKey: ["workflows"] });
  const publish = useMutation({
    mutationFn: (name: string) => workflowsApi.publish(name),
    onSuccess: async (_r, name) => {
      toast.success(`${name} published — registered with the ${PROVIDER.worker}.`);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const archive = useMutation({
    mutationFn: (name: string) => workflowsApi.archive(name),
    onSuccess: async () => {
      toast.success("Workflow archived.");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Build"
        title="Workflows"
        description={`Multi-step processes of agents, tools and reviews — designed here and run on the local engine, or as workflows hosted on ${PROVIDER.workflows} once published. Deleting one removes it here and in the workflow registry too.`}
        actions={
          <div className="flex gap-2">
            <Button asChild variant="outline">
              <Link to="/workflows/archived">
                <Archive /> Archived
              </Link>
            </Button>
            {canCreate && (
              <Button asChild>
                <Link to="/workflows/new">
                  <Plus /> New workflow
                </Link>
              </Button>
            )}
          </div>
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <DomainFilterDropdown tree={tree} selected={domains} onChange={setDomains} />
          <BulkActionBar
            selection={selection}
            noun="workflow"
            onDelete={bulk.run}
            deleting={bulk.running}
          />
        </div>
        <SortSelect options={SORTS} value={sort} onChange={setSort} />
      </div>
      {q.isLoading || (domains.length > 0 && annotations.isLoading) ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Workflow />}
          title={domains.length ? "No workflow serves these domains" : "No workflows yet"}
          description={`Plan one with AI or draw it in the builder; publishing registers it with the ${PROVIDER.worker}.`}
          action={
            canCreate && (
              <Button asChild>
                <Link to="/workflows/new">
                  <Plus /> New workflow
                </Link>
              </Button>
            )
          }
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((w) => (
            <SelectableItem key={w.name} selection={selection} id={w.name} item={w}>
              <WorkflowCard
                workflow={w}
                className="h-full"
                onRun={() => setRunning(w.name)}
                onPublish={() => publish.mutate(w.name)}
                onArchive={() => archive.mutate(w.name)}
                onDeploy={() => setDeploying(w.name)}
                onClassify={() => setClassifying(w.name)}
                onHistory={() => setHistory(w.name)}
              />
            </SelectableItem>
          ))}
        </div>
      )}
      {running && (
        <WorkflowExecutionModal
          workflowName={running}
          open
          onOpenChange={(o) => !o && setRunning(null)}
        />
      )}
      {deploying && (
        <DeployPackageModal
          workflowName={deploying}
          open
          onOpenChange={(o) => !o && setDeploying(null)}
        />
      )}
      <WorkflowClassificationModal
        workflowName={classifying}
        open={classifying !== null}
        onOpenChange={(o) => {
          if (!o) {
            setClassifying(null);
            void qc.invalidateQueries({ queryKey: ["ontology", "annotations"] });
          }
        }}
      />
      <WorkflowHistoryPanel
        name={history}
        open={history !== null}
        onOpenChange={(o) => !o && setHistory(null)}
      />
    </div>
  );
}
